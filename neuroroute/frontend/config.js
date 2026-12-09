// Where the NeuroRoute API lives. Empty means "the site that served this page", which is how
// uvicorn runs it locally (it serves both the page and the API).
// On Vercel, vercel-build.mjs writes this file again from the NEUROROUTE_API_URL setting,
// e.g. window.NEUROROUTE_API = "https://api.yourdomain.com";
window.NEUROROUTE_API = "";
