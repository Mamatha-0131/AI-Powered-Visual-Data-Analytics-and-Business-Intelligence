import os, sqlite3, secrets, json
from datetime import datetime, date
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_file, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from core.vision import analyze_file
from core.documents import ingest_document, search_chunks
from core.intelligence import correlate_event, answer_question
from core.reports import make_pdf, make_csv

BASE=os.path.dirname(os.path.abspath(__file__)); DATA=os.path.join(BASE,'data')
for folder in ['uploads','evidence','documents','exports']:
    os.makedirs(os.path.join(DATA,folder),exist_ok=True)
DB=os.path.join(DATA,'platform.db')
app=Flask(__name__); app.secret_key=os.environ.get('APP_SECRET_KEY') or 'dev-change-this-secret-key'
app.config['MAX_CONTENT_LENGTH']=200*1024*1024

def db():
    c=sqlite3.connect(DB);c.row_factory=sqlite3.Row;return c

def init_db():
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT UNIQUE,password_hash TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS media(id INTEGER PRIMARY KEY,owner_id INTEGER,filename TEXT,stored_path TEXT,kind TEXT,uploaded_at TEXT,processed INTEGER DEFAULT 0,processing_note TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS detections(id INTEGER PRIMARY KEY,media_id INTEGER,owner_id INTEGER,frame_time TEXT,label TEXT,confidence REAL,x1 REAL,y1 REAL,x2 REAL,y2 REAL,evidence_path TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,owner_id INTEGER,media_id INTEGER,event_code TEXT,type TEXT,severity TEXT,event_date TEXT,event_time TEXT,video_timestamp TEXT,confidence REAL,evidence_path TEXT,status TEXT DEFAULT 'Pending',notes TEXT DEFAULT '',correlation TEXT DEFAULT '',created_at TEXT);
        CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY,owner_id INTEGER,filename TEXT,stored_path TEXT,doc_type TEXT,uploaded_at TEXT,extracted_text TEXT);
        CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY,document_id INTEGER,owner_id INTEGER,chunk_no INTEGER,text TEXT);
        CREATE TABLE IF NOT EXISTS correlations(id INTEGER PRIMARY KEY,event_id INTEGER,document_id INTEGER,owner_id INTEGER,score REAL,reason TEXT,excerpt TEXT);
        CREATE TABLE IF NOT EXISTS qa_history(id INTEGER PRIMARY KEY,owner_id INTEGER,question TEXT,answer TEXT,sources TEXT,created_at TEXT);
        ''')
        if not c.execute('SELECT id FROM users LIMIT 1').fetchone():
            c.execute('INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)',('admin',generate_password_hash('ChangeMe123!'),datetime.now().isoformat()))

def login_required(f):
    @wraps(f)
    def wrapped(*a,**kw):
        if not session.get('uid'): return redirect(url_for('login'))
        return f(*a,**kw)
    return wrapped

def owned(sql,args=()):
    with db() as c:return c.execute(sql,args).fetchall()

@app.route('/')
def home():return redirect(url_for('dashboard') if session.get('uid') else url_for('login'))
@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        with db() as c:u=c.execute('SELECT * FROM users WHERE username=?',(request.form.get('username','').strip(),)).fetchone()
        if u and check_password_hash(u['password_hash'],request.form.get('password','')):
            session.clear();session['uid']=u['id'];session['username']=u['username'];return redirect(url_for('dashboard'))
        flash('Incorrect username or password','error')
    return render_template('login.html')
@app.route('/register',methods=['GET','POST'])
def register():
    if request.method=='POST':
        name=request.form.get('username','').strip();pw=request.form.get('password','')
        if len(name)<3 or len(pw)<8:flash('Username must be 3+ characters and password at least 8 characters','error')
        else:
            try:
                with db() as c:c.execute('INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)',(name,generate_password_hash(pw),datetime.now().isoformat()))
                flash('Account created. Please sign in.','success');return redirect(url_for('login'))
            except sqlite3.IntegrityError:flash('That username is already taken','error')
    return render_template('register.html')
@app.route('/logout')
def logout():session.clear();return redirect(url_for('login'))

@app.route('/dashboard')
@login_required
def dashboard():
    uid=session['uid']
    with db() as c:
        events=c.execute('''SELECT e.*,m.filename FROM events e LEFT JOIN media m ON m.id=e.media_id WHERE e.owner_id=? ORDER BY e.id DESC LIMIT 100''',(uid,)).fetchall()
        media=c.execute('SELECT * FROM media WHERE owner_id=? ORDER BY id DESC',(uid,)).fetchall()
        docs=c.execute('SELECT id,filename,doc_type,uploaded_at FROM documents WHERE owner_id=? ORDER BY id DESC',(uid,)).fetchall()
        counts=c.execute("SELECT status,count(*) n FROM events WHERE owner_id=? GROUP BY status",(uid,)).fetchall()
    return render_template('dashboard.html',events=events,media=media,docs=docs,counts={r['status']:r['n'] for r in counts})

@app.route('/media/upload',methods=['POST'])
@login_required
def media_upload():
    f=request.files.get('media');allowed={'.jpg','.jpeg','.png','.bmp','.webp','.mp4','.avi','.mov','.mkv'}
    if not f or not f.filename:flash('Select an image or video','error');return redirect(url_for('dashboard'))
    name=secure_filename(f.filename);ext=os.path.splitext(name)[1].lower()
    if ext not in allowed:flash('Unsupported file format','error');return redirect(url_for('dashboard'))
    stored=secrets.token_hex(6)+'_'+name;path=os.path.join(DATA,'uploads',stored);f.save(path);kind='video' if ext in {'.mp4','.avi','.mov','.mkv'} else 'image'
    with db() as c:cur=c.execute('INSERT INTO media(owner_id,filename,stored_path,kind,uploaded_at) VALUES(?,?,?,?,?)',(session['uid'],name,path,kind,datetime.now().isoformat()));mid=cur.lastrowid
    try:
        result=analyze_file(path,kind,os.path.join(DATA,'evidence'),mid)
        with db() as c:
            for d in result['detections']:
                c.execute('INSERT INTO detections(media_id,owner_id,frame_time,label,confidence,x1,y1,x2,y2,evidence_path) VALUES(?,?,?,?,?,?,?,?,?,?)',(mid,session['uid'],d['time'],d['label'],d['confidence'],*d['box'],d.get('evidence','')))
            for ev in result['events']:
                code=f"SAFE-{mid:05d}-{secrets.token_hex(2).upper()}"
                c.execute('INSERT INTO events(owner_id,media_id,event_code,type,severity,event_date,event_time,video_timestamp,confidence,evidence_path,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(session['uid'],mid,code,ev['type'],ev['severity'],date.today().isoformat(),datetime.now().strftime('%H:%M:%S'),ev['timestamp'],ev['confidence'],ev['evidence'],ev['notes'],datetime.now().isoformat()))
        # Correlate each new event with indexed safety docs
        with db() as c: new=c.execute('SELECT * FROM events WHERE media_id=? AND owner_id=?',(mid,session['uid'])).fetchall()
        for ev in new:correlate_event(ev['id'],session['uid'])
        note=f"Processed {result['frames']} frame(s), recorded {len(result['detections'])} detections and {len(result['events'])} potential event(s)."
        if result.get('warning'):note+=' '+result['warning']
        flash(note,'success')
    except Exception as e:
        app.logger.exception('Media processing failed');flash('File saved, but analysis failed: '+str(e),'error')
    with db() as c:c.execute('UPDATE media SET processed=1,processing_note=? WHERE id=?',(result.get('summary','Processed') if 'result' in locals() else 'Processing error',mid))
    return redirect(url_for('dashboard'))

@app.route('/documents/upload',methods=['POST'])
@login_required
def document_upload():
    f=request.files.get('document');allowed={'.pdf','.docx','.txt','.md'}
    if not f or not f.filename:flash('Select a document','error');return redirect(url_for('dashboard'))
    name=secure_filename(f.filename);ext=os.path.splitext(name)[1].lower()
    if ext not in allowed:flash('Supported formats: PDF, DOCX, TXT, Markdown','error');return redirect(url_for('dashboard'))
    path=os.path.join(DATA,'documents',secrets.token_hex(6)+'_'+name);f.save(path)
    try:
        text,chunks,meta=ingest_document(path)
        with db() as c:
            cur=c.execute('INSERT INTO documents(owner_id,filename,stored_path,doc_type,uploaded_at,extracted_text) VALUES(?,?,?,?,?,?)',(session['uid'],name,path,ext,datetime.now().isoformat(),text));did=cur.lastrowid
            c.executemany('INSERT INTO chunks(document_id,owner_id,chunk_no,text) VALUES(?,?,?,?)',[(did,session['uid'],i,x) for i,x in enumerate(chunks)])
        flash(f'Indexed {name}: {len(chunks)} text chunks. {meta}','success')
        # Re-run correlations for current events when docs added
        with db() as c:evs=c.execute('SELECT id FROM events WHERE owner_id=?',(session['uid'],)).fetchall()
        for e in evs:correlate_event(e['id'],session['uid'])
    except Exception as e:app.logger.exception('Document ingest');flash('Document processing failed: '+str(e),'error')
    return redirect(url_for('dashboard'))

@app.route('/documents')
@login_required
def documents():
    docs=owned('SELECT id,filename,doc_type,uploaded_at FROM documents WHERE owner_id=? ORDER BY id DESC',(session['uid'],))
    q=request.args.get('q','').strip();results=[]
    if q:
        with db() as c:chunks=c.execute('SELECT chunks.text,chunks.chunk_no,documents.filename,documents.id doc_id FROM chunks JOIN documents ON documents.id=chunks.document_id WHERE chunks.owner_id=?',(session['uid'],)).fetchall()
        results=search_chunks(q,[dict(x) for x in chunks],top_k=8)
    return render_template('documents.html',docs=docs,q=q,results=results)
@app.route('/documents/<int:did>')
@login_required
def document_view(did):
    with db() as c:d=c.execute('SELECT * FROM documents WHERE id=? AND owner_id=?',(did,session['uid'])).fetchone()
    if not d:abort(404)
    return render_template('document_view.html',doc=d)

@app.route('/events/<int:eid>/status',methods=['POST'])
@login_required
def event_status(eid):
    status=request.form.get('status');note=request.form.get('notes','')
    if status not in ['Pending','Confirmed','Rejected']:abort(400)
    with db() as c:c.execute('UPDATE events SET status=?,notes=? WHERE id=? AND owner_id=?',(status,note,eid,session['uid']))
    flash('Review saved','success');return redirect(request.referrer or url_for('dashboard'))
@app.route('/events/<int:eid>')
@login_required
def event_detail(eid):
    with db() as c:
        e=c.execute('SELECT e.*,m.filename FROM events e JOIN media m ON m.id=e.media_id WHERE e.id=? AND e.owner_id=?',(eid,session['uid'])).fetchone()
        correlations=c.execute('SELECT c.*,d.filename FROM correlations c JOIN documents d ON d.id=c.document_id WHERE c.event_id=? AND c.owner_id=? ORDER BY score DESC',(eid,session['uid'])).fetchall()
    if not e:abort(404)
    return render_template('event_detail.html',event=e,correlations=correlations)

@app.route('/analytics')
@login_required
def analytics():return render_template('analytics.html')
@app.route('/api/analytics')
@login_required
def analytics_data():
    with db() as c:
        rows=c.execute('SELECT type,severity,status,event_date,confidence FROM events WHERE owner_id=?',(session['uid'],)).fetchall()
    def count(key):
        from collections import Counter
        cc=Counter(r[key] or 'Unknown' for r in rows);return {'labels':list(cc.keys()),'values':list(cc.values())}
    daily={}
    for r in rows:daily[r['event_date']]=daily.get(r['event_date'],0)+1
    return jsonify(total=len(rows),types=count('type'),severity=count('severity'),status=count('status'),dates={'labels':sorted(daily),'values':[daily[k] for k in sorted(daily)]},confidence=[round(float(r['confidence'] or 0)*100,2) for r in rows])

@app.route('/intelligence')
@login_required
def intelligence():
    with db() as c:rows=c.execute('SELECT * FROM events WHERE owner_id=? ORDER BY id DESC',(session['uid'],)).fetchall()
    return render_template('intelligence.html',events=rows)
@app.route('/qa',methods=['GET','POST'])
@login_required
def qa():
    question=request.form.get('question','').strip() if request.method=='POST' else '';answer=None;sources=[]
    if question:
        with db() as c:
            chunks=c.execute('SELECT chunks.text,chunks.chunk_no,documents.filename,documents.id doc_id FROM chunks JOIN documents ON documents.id=chunks.document_id WHERE chunks.owner_id=?',(session['uid'],)).fetchall()
            ev=c.execute('SELECT event_code,type,severity,event_date,video_timestamp,status,notes,correlation FROM events WHERE owner_id=? ORDER BY id DESC LIMIT 100',(session['uid'],)).fetchall()
        answer,sources=answer_question(question,[dict(x) for x in chunks],[dict(x) for x in ev])
        with db() as c:c.execute('INSERT INTO qa_history(owner_id,question,answer,sources,created_at) VALUES(?,?,?,?,?)',(session['uid'],question,answer,json.dumps(sources),datetime.now().isoformat()))
    return render_template('qa.html',question=question,answer=answer,sources=sources)
@app.route('/reports/csv')
@login_required
def csv_download():
    with db() as c:rows=c.execute('SELECT event_code,type,severity,event_date,event_time,video_timestamp,confidence,status,notes FROM events WHERE owner_id=? ORDER BY id DESC',(session['uid'],)).fetchall()
    return send_file(make_csv(rows),mimetype='text/csv',as_attachment=True,download_name='safety_events.csv')
@app.route('/reports/pdf')
@login_required
def pdf_download():
    with db() as c:rows=c.execute('SELECT event_code,type,severity,event_date,event_time,video_timestamp,confidence,status,notes FROM events WHERE owner_id=? ORDER BY id DESC',(session['uid'],)).fetchall()
    return send_file(make_pdf(rows,session['username']),mimetype='application/pdf',as_attachment=True,download_name='safety_events.pdf')
@app.route('/evidence/<int:eid>')
@login_required
def evidence(eid):
    with db() as c:r=c.execute('SELECT evidence_path FROM events WHERE id=? AND owner_id=?',(eid,session['uid'])).fetchone()
    if not r or not r['evidence_path'] or not os.path.isfile(r['evidence_path']):abort(404)
    return send_file(r['evidence_path'])
@app.route('/health')
def health():return jsonify(status='ok')
init_db()
if __name__=='__main__':app.run(debug=os.environ.get('FLASK_DEBUG','0')=='1')
