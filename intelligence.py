from core.documents import search_chunks
import os

def correlate_event(event_id,uid):
    import sqlite3
    from app import DB
    con=sqlite3.connect(DB);con.row_factory=sqlite3.Row
    event=con.execute('SELECT * FROM events WHERE id=? AND owner_id=?',(event_id,uid)).fetchone()
    if not event:con.close();return
    chunks=con.execute('SELECT chunks.text,chunks.chunk_no,documents.filename,documents.id doc_id FROM chunks JOIN documents ON documents.id=chunks.document_id WHERE chunks.owner_id=?',(uid,)).fetchall();con.close()
    query=f"Workplace safety rule related to {event['type']} incident. Severity {event['severity']}. {event['notes']}"
    results=search_chunks(query,[dict(x) for x in chunks],top_k=5)
    con=sqlite3.connect(DB);con.execute('DELETE FROM correlations WHERE event_id=?',(event_id,))
    for r in results:
        reason=f"Text similarity {r['score']:.3f}; matched incident terms and safety context."
        con.execute('INSERT INTO correlations(event_id,document_id,owner_id,score,reason,excerpt) VALUES(?,?,?,?,?,?)',(event_id,r['doc_id'],uid,r['score'],reason,r['text']))
    summary='\n'.join([f"{r['filename']} (relevance {r['score']:.2f}): {r['text'][:300]}" for r in results])
    con.execute('UPDATE events SET correlation=? WHERE id=?',(summary,event_id));con.commit();con.close()

def answer_question(question,chunks,events):
    retrieved=search_chunks(question,chunks,top_k=5)
    # Add event context for queries that may ask about incidents/observed events
    qlow=question.lower();event_terms=['incident','violation','event','detected','helmet','vest','hazard','risk']
    relevant_events=[]
    if any(t in qlow for t in event_terms):
        relevant_events=[e for e in events if any(word in (e['type']+' '+e.get('notes','')).lower() for word in qlow.split() if len(word)>3)][:8]
        if not relevant_events:relevant_events=events[:5]
    # Optional grounded generative answer via OpenAI-compatible API; API key is user-provided.
    api_key=os.environ.get('OPENAI_API_KEY');model=os.environ.get('OPENAI_MODEL','gpt-4o-mini')
    context='\n\n'.join(f"[Source {i+1}: {r['filename']} · chunk {r['chunk_no']}] {r['text']}" for i,r in enumerate(retrieved))
    evcontext='\n'.join(f"Event {e['event_code']}: {e['type']}; severity {e['severity']}; status {e['status']}; timestamp {e['video_timestamp']}; notes {e['notes']}" for e in relevant_events)
    sources=[{'filename':r['filename'],'document_id':r['doc_id'],'chunk':r['chunk_no'],'score':round(r['score'],3),'excerpt':r['text']} for r in retrieved]
    if api_key and (context or evcontext):
        try:
            from openai import OpenAI
            client=OpenAI(api_key=api_key)
            resp=client.chat.completions.create(model=model,temperature=0.1,messages=[{'role':'system','content':'Answer only using the provided retrieved sources and event records. If evidence is insufficient, clearly say so. Cite source filenames and chunk numbers inline. Do not claim AI detections are confirmed violations; they are potential findings requiring human review.'},{'role':'user','content':f'Question: {question}\n\nDOCUMENT SOURCES:\n{context}\n\nEVENT RECORDS:\n{evcontext}'}])
            answer=resp.choices[0].message.content
            return answer,sources
        except Exception as e:pass
    if not retrieved and not relevant_events:return 'I could not find relevant indexed document passages or incident records for this question. Upload relevant source documents or try a more specific question.',[]
    parts=['**Retrieved evidence (local retrieval mode)**']
    if retrieved:
        parts.append('The following passages are the closest matches. This offline mode presents evidence excerpts rather than generating unsupported claims.')
        for i,r in enumerate(retrieved,1):parts.append(f"\n**Source {i}: {r['filename']} · chunk {r['chunk_no']} · relevance {r['score']:.2f}**\n{r['text']}")
    if relevant_events:
        parts.append('\n**Relevant event records**')
        for e in relevant_events:parts.append(f"- {e['event_code']}: {e['type']} ({e['severity']}, {e['status']}) at {e['video_timestamp']}. {e.get('notes','')}")
    return '\n'.join(parts),sources
