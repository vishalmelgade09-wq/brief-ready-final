// Address of the BriefReady backend.
// "" (empty) = the same server that served this page. This is the normal case:
// start_briefready.bat serves the website and the API together on http://localhost:8000
window.BRIEFREADY_API_URL = (location.protocol === "file:") ? "http://localhost:8000" : "";
