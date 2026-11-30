(function (root) {
  "use strict";
  const base = (root.MEETING_API_BASE || "").replace(/\/$/, "");
  let token = "";
  try { token = sessionStorage.getItem("meeting.access") || ""; } catch (_) {}
  root.MeetingAPI = {
    url: (path) => base + path,
    token: () => token,
    setToken(value) {
      token = value;
      try {
        if (value) sessionStorage.setItem("meeting.access", value);
        else sessionStorage.removeItem("meeting.access");
      } catch (_) {}
    },
    fetch(path, options = {}) {
      const headers = new Headers(options.headers || {});
      if (token) headers.set("Authorization", "Bearer " + token);
      return fetch(base + path, {...options, headers});
    },
    media(path, session) {
      const url = new URL(base + path, location.href);
      if (session.media_token) url.searchParams.set("access", session.media_token);
      return url.href;
    },
  };
})(window);
