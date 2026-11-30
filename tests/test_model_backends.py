import json
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import model_backends as backends
import services


def test_local_writer_uses_only_configured_endpoint(monkeypatch):
    monkeypatch.setenv('OLLAMA_BASE_URL','http://127.0.0.1:8081/v1')
    monkeypatch.setenv('OLLAMA_MODEL','local-qwen')
    seen=[]
    class Response:
        ok=True
        def json(self):return {'choices':[{'message':{'content':'# Local report'},'finish_reason':'stop'}]}
    def post(url,**kwargs):seen.append((url,kwargs));return Response()
    monkeypatch.setattr(backends.requests,'post',post)
    text,model=backends.OllamaWriter().write([{'role':'user','content':'test'}])
    assert model=='local-qwen' and text=='# Local report'
    assert seen[0][0]=='http://127.0.0.1:8081/v1/chat/completions'
    assert 'Authorization' not in seen[0][1].get('headers',{})


def test_local_failure_never_calls_paid_fallback(monkeypatch):
    seen=[]
    class Response:ok=False;status_code=503
    monkeypatch.setattr(backends.requests,'post',lambda url,**kw:seen.append(url) or Response())
    with pytest.raises(RuntimeError,match='no paid provider'):
        backends.OllamaWriter().write([{'role':'user','content':'x'}])
    assert len(seen)==1


def test_truncated_local_report_is_not_accepted(monkeypatch):
    class Response:
        ok=True
        def json(self):return {'choices':[{'finish_reason':'length','message':{'content':'incomplete'}}]}
    monkeypatch.setattr(backends.requests,'post',lambda *a,**k:Response())
    with pytest.raises(RuntimeError,match='output limit'):backends.OllamaWriter().write([])


def test_long_transcript_processes_every_segment():
    calls=[]
    class Writer:
        def write(self,messages):
            calls.append(messages[-1]['content']);return '[00:00] Decision recorded; owner explicitly named.', 'local'
    segments=[{'start':i*60,'text':f'Unique{i} '+('speech '*350)} for i in range(10)]
    evidence,reduced=backends.reduce_transcript(Writer(),segments,lambda s:None)
    assert reduced and evidence
    for i in range(10):assert any(f'Unique{i} ' in c for c in calls)
    assert all(len(c)<5600 for c in calls)
    assert '[09:00]' in calls[-1]


def test_short_transcript_keeps_text_without_summarizing():
    class Writer:
        def write(self,*a):raise AssertionError('No summary needed')
    text,reduced=backends.reduce_transcript(Writer(),[{'start':65,'text':'Juma agreed.'}],lambda s:None)
    assert not reduced and text=='[01:05] Juma agreed.\n'


def test_existing_cloud_model_setting_does_not_override_local(tmp_path,monkeypatch):
    monkeypatch.setenv('REPORT_PROVIDER','ollama')
    store=services.Store(tmp_path/'data');store.set_settings({'model':'google/gemini-2.5-pro'})
    processor=services.Processor(store,transcriber=object())
    assert processor._model(None)==processor.writer.model


def test_report_only_reuses_transcript_and_marks_summary(tmp_path):
    store=services.Store(tmp_path/'data')
    meta=store.create('Existing recording','en','same','upload');sid=meta['id']
    store.write_json(sid,'transcript.json',[{'start':0,'end':20,'text':'Agreed to review the forecast.'}])
    before=store.read_text(sid,'transcript.json')
    class NoTranscription:
        def transcribe(self,*a):raise AssertionError('Must reuse saved transcript')
    class Writer:
        name='ollama';model='local';bounded_context=True
        def write(self,messages,model=None):return '# Report\n\n## Decisions\nReview forecast.', 'local'
    processor=services.Processor(store,transcriber=NoTranscription(),writer=Writer())
    processor._run(sid,False,None)
    assert store.load(sid)['status']=='done'
    assert store.load(sid)['report_provider']=='ollama'
    assert store.load(sid)['report_review_required']
    assert store.read_text(sid,'transcript.json')==before


def test_unknown_provider_fails_closed(tmp_path,monkeypatch):
    monkeypatch.setenv('REPORT_PROVIDER','unrecognised')
    with pytest.raises(ValueError,match='REPORT_PROVIDER'):
        services.Processor(services.Store(tmp_path/'data'),transcriber=object())


def test_invented_deadline_is_flagged_and_slides_use_saved_report(tmp_path):
    store=services.Store(tmp_path/'data');sid=store.create('Review test','en','same','transcript')['id']
    store.write_json(sid,'transcript.json',[{'start':0,'end':10,'text':'The team will review the report.'}])
    class Writer:
        name='ollama';model='local';bounded_context=True;calls=0
        def write(self,messages,model=None):
            self.calls+=1
            return '# Report\n\n## Actions\nTeam to review as soon as possible.', 'local'
    writer=Writer();processor=services.Processor(store,transcriber=object(),writer=writer)
    processor._run(sid,False,None)
    assert writer.calls==1
    assert 'absent' in store.load(sid)['report_review_flags'][0]
    assert store.read_json(sid,'slides.json')['slides']
