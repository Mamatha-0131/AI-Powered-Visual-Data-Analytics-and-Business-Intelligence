import os,cv2
from datetime import timedelta

def timestamp(seconds):
    seconds=int(seconds);return f'{seconds//3600:02d}:{(seconds%3600)//60:02d}:{seconds%60:02d}'
def names(model_result):return model_result.names

def analyze_file(path,kind,evidence_dir,media_id):
    from ultralytics import YOLO
    weights=os.environ.get('YOLO_MODEL_PATH','yolov8n.pt')
    model=YOLO(weights)
    frames=[];warning=''
    if kind=='image':
        img=cv2.imread(path)
        if img is None:raise ValueError('Could not read image')
        frames=[(img,0.0)]
    else:
        cap=cv2.VideoCapture(path)
        if not cap.isOpened():raise ValueError('Could not open video')
        fps=cap.get(cv2.CAP_PROP_FPS) or 25;total=int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        # analyze up to 120 uniformly spaced frames; configurable sampling
        maxframes=int(os.environ.get('VIDEO_SAMPLE_LIMIT','120'));step=max(1,total//maxframes)
        frame_i=0
        while frame_i<total:
            cap.set(cv2.CAP_PROP_POS_FRAMES,frame_i);ok,frame=cap.read()
            if not ok:break
            frames.append((frame,frame_i/fps));frame_i+=step
        cap.release()
    dets=[];events=[];seen=set();ppe_supported=False
    personlabels={'person','worker','human'};helmetlabels={'helmet','hardhat','hard hat','safety helmet'};vestlabels={'vest','safety vest','reflective vest','hi-vis vest'}
    hazard_keywords={'fire':'Fire/smoke hazard','smoke':'Fire/smoke hazard','spill':'Spill hazard','forklift':'Vehicle/workplace hazard'}
    for frame,sec in frames:
        result=model.predict(frame,conf=float(os.environ.get('YOLO_CONF','0.25')),verbose=False)[0]
        boxes=[]
        if result.boxes is not None:
            for b in result.boxes:
                label=str(result.names[int(b.cls[0])]).lower().strip();conf=float(b.conf[0]);xy=[float(x) for x in b.xyxy[0].tolist()]
                boxes.append({'label':label,'confidence':conf,'box':xy})
        labels={b['label'] for b in boxes};ppe_supported |= bool(labels & (helmetlabels|vestlabels))
        # Save annotated frame only when detections are present
        annotated=result.plot()
        evid=''
        if boxes:
            evid=os.path.join(evidence_dir,f'media{media_id}_{timestamp(sec).replace(":","-")}.jpg');cv2.imwrite(evid,annotated)
        for b in boxes:dets.append({'time':timestamp(sec),'label':b['label'],'confidence':b['confidence'],'box':b['box'],'evidence':evid})
        people=[b for b in boxes if b['label'] in personlabels]
        helmets=[b for b in boxes if b['label'] in helmetlabels];vests=[b for b in boxes if b['label'] in vestlabels]
        # Only generate missing PPE findings if the model actually includes PPE labels.
        if ppe_supported:
            for p in people:
                x1,y1,x2,y2=p['box'];w=x2-x1;h=y2-y1
                # Associate PPE boxes whose centers fall inside upper-person regions.
                def assoc(items,region):
                    for z in items:
                        a,b,c,d=z['box'];cx=(a+c)/2;cy=(b+d)/2
                        if x1<=cx<=x2 and region[0]<=cy<=region[1]:return True
                    return False
                hashelmet=assoc(helmets,(y1,y1+h*.38));hasvest=assoc(vests,(y1+h*.25,y1+h*.72))
                if not hashelmet:
                    key=(timestamp(sec),'missing helmet',tuple(round(x) for x in p['box']))
                    if key not in seen:seen.add(key);events.append({'type':'Potential missing helmet','severity':'High','timestamp':timestamp(sec),'confidence':p['confidence'],'evidence':evid,'notes':'Model detected person without an associated helmet detection in upper-body region; human review required.'})
                if not hasvest:
                    key=(timestamp(sec),'missing vest',tuple(round(x) for x in p['box']))
                    if key not in seen:seen.add(key);events.append({'type':'Potential missing safety vest','severity':'Medium','timestamp':timestamp(sec),'confidence':p['confidence'],'evidence':evid,'notes':'Model detected person without an associated vest detection in torso region; human review required.'})
        else:
            warning='The selected model has no PPE classes. No missing-PPE events were inferred. Use a PPE-trained model with person/helmet/vest labels to enable PPE rule checks.'
        for b in boxes:
            for key,typ in hazard_keywords.items():
                if key in b['label']:
                    events.append({'type':typ,'severity':'High','timestamp':timestamp(sec),'confidence':b['confidence'],'evidence':evid,'notes':f'Model class {b["label"]} detected; verify visually.'})
    # Aggregate repeat frames into one record per type/time segment (reduce duplicates)
    compact=[];event_seen=set()
    for ev in events:
        key=(ev['type'],ev['timestamp'])
        if key not in event_seen:event_seen.add(key);compact.append(ev)
    return {'detections':dets,'events':compact,'frames':len(frames),'warning':warning,'summary':f'{len(frames)} sampled frames processed'}
