import os,re

def ingest_document(path):
    ext=os.path.splitext(path)[1].lower();meta='text extraction'
    if ext=='.pdf':
        from pypdf import PdfReader
        text='\n'.join(p.extract_text() or '' for p in PdfReader(path).pages)
        if len(text.strip())<30:
            try:
                import pytesseract
                from pdf2image import convert_from_path
                pages=convert_from_path(path)
                text='\n'.join(pytesseract.image_to_string(im) for im in pages);meta='OCR extraction (requires Tesseract and Poppler installed)'
            except Exception:meta='Scanned PDF detected; OCR dependencies may not be installed'
    elif ext=='.docx':
        from docx import Document
        doc=Document(path);text='\n'.join([p.text for p in doc.paragraphs]+[' '.join(c.text for row in t.rows for c in row.cells) for t in doc.tables])
    else:text=open(path,encoding='utf-8',errors='replace').read()
    text=clean(text)
    if not text:raise ValueError('No text extracted from file')
    # Paragraph-aware chunks with a maximum size and overlap
    paras=[p.strip() for p in re.split(r'\n{1,}|(?<=[.!?])\s+',text) if p.strip()]
    chunks=[];buf=''
    for p in paras:
        if len(buf)+len(p)>1000 and buf:chunks.append(buf);buf=buf[-120:]
        buf=(buf+' '+p).strip()
    if buf:chunks.append(buf)
    return text,chunks,meta

def clean(t):
    t=t.replace('\x00',' ');t=re.sub(r'[ \t]+',' ',t);t=re.sub(r'\n\s*\n\s*\n+','\n\n',t);return t.strip()

def search_chunks(query,chunks,top_k=5):
    if not chunks:return []
    try:
        from sentence_transformers import SentenceTransformer
        model=SentenceTransformer(os.environ.get('EMBEDDING_MODEL','all-MiniLM-L6-v2'))
        vec=model.encode([query]+[c['text'] for c in chunks],normalize_embeddings=True);scores=vec[1:]@vec[0]
    except Exception:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        mat=TfidfVectorizer(stop_words='english').fit_transform([query]+[c['text'] for c in chunks]);scores=cosine_similarity(mat[0:1],mat[1:]).ravel()
    order=scores.argsort()[::-1][:top_k]
    out=[]
    for i in order:
        if float(scores[i])>0:out.append({**chunks[i],'score':float(scores[i])})
    return out
