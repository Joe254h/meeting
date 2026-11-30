const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

function client() {
  const calls = [];
  const storage = new Map();
  const sandbox = {window: {MEETING_API_BASE:'https://backend.example/'}, Headers, URL,
    location:{href:'https://frontend.example/'},
    sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
    fetch:(url,options)=>{calls.push({url,options}); return Promise.resolve({ok:true});}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/client.js'),'utf8'),sandbox);
  return {api:sandbox.window.MeetingAPI,calls,storage};
}

test('API requests go directly to backend with bearer authorization', async()=>{
  const {api,calls}=client();
  api.setToken('test-only-token');
  await api.fetch('/api/sessions',{headers:{'Content-Type':'application/json'}});
  assert.equal(calls[0].url,'https://backend.example/api/sessions');
  assert.equal(calls[0].options.headers.get('Authorization'),'Bearer test-only-token');
  assert.equal(calls[0].options.headers.get('Content-Type'),'application/json');
});

test('media links carry scoped media access, not the workspace secret',()=>{
  const {api}=client(); api.setToken('workspace-secret');
  const url=new URL(api.media('/api/sessions/abc/audio?download=1',{media_token:'scoped'}));
  assert.equal(url.origin,'https://backend.example');
  assert.equal(url.searchParams.get('access'),'scoped');
  assert.equal(url.searchParams.get('download'),'1');
  assert.ok(!url.href.includes('workspace-secret'));
});

test('sign out removes the credential from tab storage and subsequent requests',async()=>{
  const {api,calls,storage}=client(); api.setToken('test-only-token'); api.setToken('');
  await api.fetch('/api/config');
  assert.equal(storage.has('meeting.access'),false);
  assert.equal(calls[0].options.headers.has('Authorization'),false);
});
