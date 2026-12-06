import unittest
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from app.main import app
from app.api.auth import require_access
from app.services.auth import Principal

class PublishAccessTests(unittest.TestCase):
 def tearDown(self):app.dependency_overrides.clear()
 def test_unauthenticated_and_member_requests_cannot_reach_publishing(self):
  client=TestClient(app)
  with patch('app.api.auth._resolve',return_value=None):self.assertEqual(client.get('/api/publishhub/platforms').status_code,401)
  with patch('app.api.auth._resolve',return_value=Principal(1,'member','member')):self.assertEqual(client.get('/api/publishhub/platforms').status_code,403)
 def test_gateway_has_no_arbitrary_forwarding(self):
  app.dependency_overrides[require_access]=lambda:None
  with patch('app.api.publishhub.httpx.AsyncClient') as upstream:
   response=TestClient(app).get('/api/publishhub/private/config')
   self.assertEqual(response.status_code,404);upstream.assert_not_called()
 def test_workbuddy_inherits_admin_boundary(self):
  client=TestClient(app)
  for path in ('workflow','settings','days/2026-11-05'):
   with patch('app.api.auth._resolve',return_value=None):self.assertEqual(client.get('/api/publishhub/workbuddy/'+path).status_code,401)
   with patch('app.api.auth._resolve',return_value=Principal(1,'member','member')):self.assertEqual(client.get('/api/publishhub/workbuddy/'+path).status_code,403)
 def test_workbuddy_only_proxies_allowed_paths_and_keeps_bridge_token_on_server(self):
  app.dependency_overrides[require_access]=lambda:None
  seen={}
  async def handler(request):
   seen['headers']=request.headers;seen['url']=str(request.url)
   return httpx.Response(200,json={'ok':True,'jobs':[]})
  real=httpx.AsyncClient
  def client(**kwargs):return real(transport=httpx.MockTransport(handler))
  with patch('app.api.publishhub.Path.read_text',return_value='internal-test'),patch('app.api.publishhub.httpx.AsyncClient',side_effect=client):
   response=TestClient(app).get('/api/publishhub/workbuddy/workflow',headers={'Cookie':'user=session'})
   denied=TestClient(app).get('/api/publishhub/workbuddy/private/config')
  self.assertEqual(response.status_code,200);self.assertEqual(denied.status_code,404)
  self.assertTrue(seen['url'].endswith(':8787/api/workflow'))
  self.assertEqual(seen['headers']['x-wbc-token'],'internal-test');self.assertNotIn('cookie',seen['headers']);self.assertNotIn('internal-test',response.text)
 def test_multipart_upload_stream_and_query_are_preserved_without_credentials(self):
  app.dependency_overrides[require_access]=lambda:None
  seen={}
  async def handler(request):
   seen['body']=await request.aread();seen['headers']=request.headers;seen['url']=str(request.url)
   return httpx.Response(200,json={'files':[{'path':'/shared-media/test.mp4','name':'test.mp4'}]})
  real=httpx.AsyncClient
  def client(**kwargs):return real(transport=httpx.MockTransport(handler))
  with patch('app.api.publishhub.httpx.AsyncClient',side_effect=client):
   response=TestClient(app).post('/api/publishhub/upload?check=1',files={'files':('test.mp4',b'media-test','video/mp4')},headers={'Cookie':'private=session','Authorization':'Bearer private-user-token'})
  self.assertEqual(response.status_code,200);self.assertIn(b'media-test',seen['body']);self.assertIn('multipart/form-data',seen['headers']['content-type']);self.assertTrue(seen['url'].endswith('/api/upload?check=1'));self.assertNotIn('cookie',seen['headers']);self.assertNotIn('authorization',seen['headers'])

if __name__=='__main__':unittest.main()
