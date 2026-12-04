import io,csv
from reportlab.lib.pagesizes import landscape,A4
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet

def make_csv(rows):
    s=io.StringIO();w=csv.writer(s);w.writerow(['Event ID','Type','Severity','Date','Time','Video Timestamp','Confidence','Review Status','Notes']);w.writerows([tuple(r) for r in rows]);return io.BytesIO(s.getvalue().encode('utf-8-sig'))
def make_pdf(rows,user):
    b=io.BytesIO();doc=SimpleDocTemplate(b,pagesize=landscape(A4));styles=getSampleStyleSheet();story=[Paragraph('Workplace Safety Intelligence Report',styles['Title']),Paragraph(f'Generated for {user}',styles['Normal']),Spacer(1,12)]
    data=[['Event ID','Type','Severity','Date','Time','Video Timestamp','Confidence','Status']]
    data += [[r['event_code'],r['type'],r['severity'],r['event_date'],r['event_time'],r['video_timestamp'],f"{float(r['confidence'] or 0):.1%}",r['status']] for r in rows]
    if len(data)==1:data.append(['No events','','','','','','',''])
    t=Table(data,repeatRows=1);t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#12283f')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.4,colors.grey),('FONTSIZE',(0,0),(-1,-1),8),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#eef4f8')])]))
    story += [t,Spacer(1,10),Paragraph('AI detections are potential findings and must be reviewed by a qualified person.',styles['Italic'])];doc.build(story);return b
