import importlib.util
import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer

spec=importlib.util.spec_from_file_location('alsed_server',Path(__file__).resolve().parents[1]/'server.py')
server=importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class BackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        server.DATA=Path(cls.tmp.name)
        os.environ['ALSED_SETUP_TOKEN']='super-long-secret-for-independent-tests'
        server.init_db()
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        cls.port=cls.http.server_address[1]
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True)
        cls.thread.start()
        cls.cookie=None

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown();cls.http.server_close();cls.thread.join(timeout=3)
        cls.tmp.cleanup()
        os.environ.pop('ALSED_SETUP_TOKEN',None)

    def req(self,path,method='GET',data=None,cookie=None,csrf=True):
        connection=http.client.HTTPConnection('127.0.0.1',self.port,timeout=8)
        headers={}
        if data is not None:
            headers['Content-Type']='application/json'
        if csrf:headers['X-ALSED-Request']='1'
        if cookie or self.cookie:headers['Cookie']=cookie or self.cookie
        connection.request(method,path,body=json.dumps(data).encode() if data is not None else None,headers=headers)
        response=connection.getresponse();raw=response.read();cookie_header=response.getheader('Set-Cookie');status=response.status
        connection.close()
        return status,json.loads(raw),cookie_header

    def test_01_setup_and_auth(self):
        status,body,_=self.req('/api/bootstrap');self.assertEqual(status,200);self.assertFalse(body['initialized'])
        s,_,_=self.req('/api/setup','POST',{'setupToken':'bad','email':'owner@example.com','password':'Strong-Password-12345'})
        self.assertEqual(s,403)
        s,_,_=self.req('/api/setup','POST',{'setupToken':os.environ['ALSED_SETUP_TOKEN'],'email':'owner@example.com','password':'Strong-Password-12345'})
        self.assertEqual(s,201)
        s,_,_=self.req('/api/setup','POST',{'setupToken':os.environ['ALSED_SETUP_TOKEN'],'email':'owner@example.com','password':'Strong-Password-12345'})
        self.assertEqual(s,409)
        s,_,cookie=self.req('/api/login','POST',{'email':'owner@example.com','password':'Strong-Password-12345'})
        self.assertEqual(s,200);self.assertIn('HttpOnly',cookie)
        self.__class__.cookie=cookie.split(';')[0]
        s,b,_=self.req('/api/me');self.assertEqual(s,200);self.assertEqual(b['user']['role'],'owner')
        s,_,_=self.req('/api/entries','POST',{'kind':'meal','day':'2026-12-10','label':'Test'},csrf=False)
        self.assertEqual(s,403)

    def test_02_entries_and_profile(self):
        status,body,_=self.req('/api/entries','POST',{'kind':'sleep','day':'2026-12-10','label':'Sommeil','hours':8,'quality':'Bonne'})
        self.assertEqual(status,201);self.entry=body['id']
        status,body,_=self.req('/api/data');self.assertEqual(status,200);self.assertEqual(len(body['entries']),1)
        status,_,_=self.req('/api/entries/'+self.entry,'PUT',{'day':'2026-12-10','label':'Sommeil corrigé','hours':7.5})
        self.assertEqual(status,200)
        status,_,_=self.req('/api/profile','PUT',{'calories':3000,'protein':160})
        self.assertEqual(status,200)
        status,body,_=self.req('/api/data');self.assertEqual(body['entries'][0]['hours'],7.5);self.assertEqual(body['profile']['calories'],3000)
        status,_,_=self.req('/api/entries/'+self.entry,'DELETE');self.assertEqual(status,200)
        status,body,_=self.req('/api/data');self.assertEqual(len(body['entries']),0)

    def test_03_muscles_and_rest(self):
        status,body,_=self.req('/api/muscle-plans/2026-12-10','PUT',{'mode':'training','muscles':['Pectoraux','Triceps'],'duration':60,'effort':3,'note':'Libre'})
        self.assertEqual(status,200)
        status,body,_=self.req('/api/muscle-plans?year=2026');self.assertEqual(status,200);self.assertEqual(len(body['records']),1)
        status,body,_=self.req('/api/muscle-plans/2026-12-11','PUT',{'mode':'rest','muscles':[],'duration':0,'effort':0,'note':''})
        self.assertEqual(status,200)
        status,body,_=self.req('/api/muscle-plans?year=2026');self.assertEqual(len(body['records']),2)
        status,body,_=self.req('/api/export');self.assertEqual(status,200);self.assertEqual(len(body['musclePlans']),2)
        status,_,_=self.req('/api/muscle-plans/2026-12-10','DELETE');self.assertEqual(status,200)
        status,body,_=self.req('/api/muscle-plans?year=2026');self.assertEqual(len(body['records']),1)

    def test_04_import_is_idempotent(self):
        body={'entries':[{'id':'legacy1','kind':'meal','day':'2026-12-09','label':'Repas ancien','calories':700,'protein':36}], 'profile':{'calories':2900}}
        status,res,_=self.req('/api/import','POST',body);self.assertEqual(status,200);self.assertEqual(res['added'],1)
        status,res,_=self.req('/api/import','POST',body);self.assertEqual(res['added'],0);self.assertEqual(res['skipped'],1)
        status,res,_=self.req('/api/data');self.assertEqual(len(res['entries']),1)

    def test_05_logout(self):
        status,_,clear=self.req('/api/logout','POST',{});self.assertEqual(status,200);self.assertIn('Max-Age=0',clear)
        status,_,_=self.req('/api/me');self.assertEqual(status,401)


if __name__=='__main__':unittest.main()