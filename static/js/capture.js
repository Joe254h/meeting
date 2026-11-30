"use strict";

// Call directly from the Record click so resume() retains user activation.
window.MeetingCapture = {
  async open(includeMic) {
    let ctx, display, mic = null, micBlocked = false;
    const close = async () => {
      for (const stream of [display, mic]) stream?.getTracks().forEach(t => t.stop());
      if (ctx && ctx.state !== "closed") await ctx.close();
    };
    try {
      const Context = window.AudioContext || window.webkitAudioContext;
      if (!Context) throw new Error("This browser has no audio mixer. Use desktop Chrome or Edge.");
      ctx = new Context();
      // Start both operations before the first await. The picker also needs activation.
      const resumed = ctx.resume();
      let shared;
      try {
        shared = navigator.mediaDevices.getDisplayMedia({
          video: true,
          audio: {echoCancellation: false, noiseSuppression: false, autoGainControl: false},
          preferCurrentTab: false, selfBrowserSurface: "exclude", systemAudio: "include",
        });
      } catch (error) {
        await resumed.catch(() => {});
        throw error;
      }
      // Await both even when one fails, so any acquired stream can be stopped.
      const results = await Promise.allSettled([resumed, shared]);
      if (results[1].status === "fulfilled") display = results[1].value;
      if (results[0].status === "rejected") throw results[0].reason;
      if (results[1].status === "rejected") throw results[1].reason;
      const audio = display.getAudioTracks();
      if (!audio.length) throw new Error("No shared audio. Choose the meeting browser tab and enable ‘Also share tab audio’. For a desktop meeting on Windows, choose Entire screen and enable system audio.");
      if (audio.every(t => t.readyState === "ended")) throw new Error("Audio sharing ended. Share the meeting tab again.");
      if (includeMic) {
        try {
          mic = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}});
        } catch (_) {micBlocked = true;}
      }
      if (ctx.state !== "running") await ctx.resume();
      if (ctx.state !== "running") throw new Error("The browser audio engine is paused. Return to this page and press Record again.");
      if (audio.every(t => t.readyState === "ended")) throw new Error("Audio sharing ended before recording started. Try again.");
      const dest = ctx.createMediaStreamDestination();
      const sources = [];
      const mix = (stream) => {
        const source = ctx.createMediaStreamSource(new MediaStream(stream.getAudioTracks()));
        const analyser = ctx.createAnalyser(); analyser.fftSize = 1024;
        source.connect(analyser); source.connect(dest); sources.push(source);
        return analyser;
      };
      const anMeet = mix(display), anMe = mic ? mix(mic) : null;
      return {ctx, display, mic, micBlocked, anMeet, anMe, sources, stream: dest.stream, close};
    } catch (error) {
      await close();
      if (error.name === "NotAllowedError") throw new Error("Sharing was cancelled or blocked. Press Record, select the meeting tab and enable tab audio.");
      throw error;
    }
  },
};
