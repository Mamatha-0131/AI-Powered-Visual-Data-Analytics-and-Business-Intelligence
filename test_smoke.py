import os
os.environ['APP_SECRET_KEY']='test-key'
from app import app

def test_health():
    c=app.test_client();assert c.get('/health').json['status']=='ok'
def test_login_page():
    c=app.test_client();assert c.get('/login').status_code==200
def test_register_and_login():
    c=app.test_client();r=c.post('/register',data={'username':'test_user','password':'test_password_123'},follow_redirects=True);assert r.status_code==200
    r=c.post('/login',data={'username':'test_user','password':'test_password_123'},follow_redirects=True);assert r.status_code==200
