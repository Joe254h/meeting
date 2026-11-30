import sys,json
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import quota_guard
from gpu_provider import GPUConnection,GPUWriter
import services


def test_missing_token_stops_before_any_request(monkeypatch):
    monkeypatch.setattr(quota_guard.requests,'get',lambda *a,**k:pytest.fail('No request expected'))
    with pytest.raises(RuntimeError,match='HF_TOKEN'):quota_guard.require_gpu_quota('',90)


@pytest.mark.parametrize('data',[{'base':2400,'current':20},{'base':2400,'current':float('nan')},{}])
def test_low_or_invalid_quota_stops_gpu_calls(monkeypatch,data):
    class Response:
        ok=True
        def json(self):return data
    monkeypatch.setattr(quota_guard.requests,'get',lambda *a,**k:Response())
    with pytest.raises(RuntimeError):quota_guard.require_gpu_quota('test-token',90)


def test_quota_uses_included_allowance_and_safety_margin(monkeypatch):
    class Response:
        ok=True
        def json(self):return {'base':2400,'current':9999,'resetsAt':None}
    sent=[]
    monkeypatch.setattr(quota_guard.requests,'get',lambda url,**kw:sent.append((url,kw)) or Response())
    assert quota_guard.require_gpu_quota('test-token',90)['remaining_seconds']==2400
    assert sent[0][0]=='https://huggingface.co/api/spaces/zero-gpu/quota'
    assert sent[0][1]['headers']['Authorization']=='Bearer test-token'


def test_insufficient_quota_stops_before_gradio_upload(monkeypatch):
    class Response:ok=False
    monkeypatch.setattr(quota_guard.requests,'get',lambda *a,**k:Response())
    c=GPUConnection();c.token='test-token'
    with pytest.raises(RuntimeError,match='No GPU request'):c.predict('/transcribe',90,'fake-file','en','')
    assert c._client is None


def test_gpu_writer_rejects_truncated_output(monkeypatch):
    writer=GPUWriter()
    monkeypatch.setattr(writer.connection,'predict',lambda *a:json.dumps({'text':'partial','truncated':True}))
    with pytest.raises(RuntimeError,match='output limit'):writer.write([])


def test_retry_reuses_completed_audio_chunk(tmp_path,monkeypatch):
    monkeypatch.setattr(services,'SEGMENT_SECONDS',600)
    store=services.Store(tmp_path/'data');meta=store.create('GPU recovery','en','same','upload');sid=meta['id']
    audio=store.audio_path(sid);audio.write_bytes(b'fixed input audio')
    store.update(sid,duration_seconds=600)
    monkeypatch.setattr(services,'split_audio',lambda *a:[tmp_path/'part0.wav',tmp_path/'part1.wav'])
    class Transcriber:
        name='hf_gpu';model_name='test-whisper';model_revision='pinned';max_chunk_seconds=300;parallel=False
        def __init__(self):self.calls=[];self.fail=True
        def transcribe(self,path,language,prompt):
            self.calls.append(path.name)
            if path.name=='part1.wav' and self.fail:raise RuntimeError('Quota exhausted')
            return [services.Segment(0,10,'Verified text '+path.name)]
    transcriber=Transcriber();p=services.Processor(store,transcriber=transcriber,writer=object())
    with pytest.raises(RuntimeError,match='Quota'):p._transcribe(sid)
    transcriber.fail=False;p._transcribe(sid)
    assert transcriber.calls==['part0.wav','part1.wav','part1.wav']
    rows=store.read_json(sid,'transcript.json');assert rows[1]['start']==300
    # A changed vocabulary changes the cache key and recomputes both chunks.
    store.set_settings({'vocabulary':'New name'});p._transcribe(sid)
    assert transcriber.calls[-2:]==['part0.wav','part1.wav']
