const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function setup(options = {}) {
  const events = [], contexts = [];
  const track = (kind) => ({kind, readyState: 'live', stopped: false, stop() {this.stopped = true; this.readyState = 'ended';}});
  const audio = track('audio'), video = track('video'), micTrack = track('audio');
  if (options.ended) audio.readyState = 'ended';
  const stream = (tracks) => ({getTracks: () => tracks, getAudioTracks: () => tracks.filter(t => t.kind === 'audio')});
  const display = stream(options.noAudio ? [video] : [audio, video]);
  class Context {
    constructor() {this.state = 'suspended'; contexts.push(this); events.push('context');}
    async resume() {events.push('resume'); if (!options.suspended) this.state = 'running';}
    async close() {this.state = 'closed'; events.push('close');}
    createMediaStreamDestination() {return {stream: stream([track('audio')])};}
    createMediaStreamSource() {if (options.mixError) throw Error('Mix failed'); return {connect() {}};}
    createAnalyser() {return {};}
  }
  const window = {AudioContext: Context};
  const sandbox = {window, MediaStream: function(tracks) {return stream(tracks);}, navigator: {mediaDevices: {
    async getDisplayMedia(opts) {events.push('display'); assert.equal(opts.systemAudio, 'include'); if (options.cancel) throw Object.assign(Error('Denied'), {name: 'NotAllowedError'}); return display;},
    async getUserMedia() {events.push('mic'); if (options.micDenied) throw Error('Denied'); return stream([micTrack]);}
  }}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/js/capture.js'), 'utf8'), sandbox);
  return {open: window.MeetingCapture.open, events, contexts, audio, video, micTrack};
}
test('resumes audio before opening picker and mixes both sources', async () => {
  const f = setup(); const c = await f.open(true);
  assert.deepEqual(f.events.slice(0, 3), ['context', 'resume', 'display']);
  assert.equal(c.ctx.state, 'running'); assert.ok(c.anMeet && c.anMe);
  await c.close(); assert.ok(f.audio.stopped && f.video.stopped && f.micTrack.stopped);
});
for (const [name, opts, message] of [
  ['refuses video without shared audio', {noAudio:true}, /share tab audio/i],
  ['cleans up cancelled picker', {cancel:true}, /Sharing was cancelled/],
  ['refuses ended shared track', {ended:true}, /ended/],
  ['cleans up mixer failure', {mixError:true}, /Mix failed/],
  ['refuses suspended mixer', {suspended:true}, /audio engine/i]
]) test(name, async () => {
  const f=setup(opts); await assert.rejects(f.open(true), message);
  assert.equal(f.contexts[0].state, 'closed');
  if (!opts.cancel) assert.ok(f.video.stopped);
});
test('continues with tab audio when microphone is denied', async () => {
  const f=setup({micDenied:true}); const c=await f.open(true);
  assert.equal(c.micBlocked, true); assert.equal(c.mic, null); assert.equal(c.anMe, null); await c.close();
});
test('does not request microphone when disabled', async () => {
  const f=setup(); const c=await f.open(false);
  assert.equal(c.mic, null); assert.ok(!f.events.includes('mic')); await c.close();
});
