# PaperTrail: frontend

The web app for PaperTrail. Students search for research papers or upload their own PDFs,
ask questions about them, and check every answer against the passage it came from.

Built with React, Vite and React Router.

## Run it

You need Node 20.19+ (or 22.12+).

```bash
cd frontend
npm install
npm run dev
```

Open the address Vite prints (usually http://localhost:5173).

| Command | What it does |
|---|---|
| `npm run dev` | Starts the dev server |
| `npm run build` | Builds the app into `dist/` |
| `npm run preview` | Serves the built app locally |
| `npm run lint` | Runs ESLint |

## Demo mode and live mode

The app has two modes. You switch between them with one setting.

**Demo mode (default).** Nothing to set up. Search returns a small built-in list of sample
papers, and processing and answers are simulated. Use it to work on how things look.

**Live mode.** The app talks to the real backend. Create `frontend/.env.local`
(it is git-ignored) with:

```
API_URL=http://localhost:8000
API_TOKEN=your-token-here
```

Then restart `npm run dev`. The token comes from the backend:
`docker compose run --rm api python -m scripts.create_user you@example.org`.

The browser only talks to `/api` on the dev server. The dev server forwards the call to
`API_URL` and adds the token, so the token never reaches the browser and there are no CORS
problems. See `vite.config.js`.

## What is connected to the backend

| Feature | Endpoint | Status |
|---|---|---|
| Search papers | `POST /search` | Connected (live mode) |
| Upload a PDF | `POST /papers/upload` | Not yet (demo) |
| Add a paper found in search | `POST /papers/ingest` | Not yet (demo) |
| Paper status (queued, reading, ready, failed) | `GET /papers/{id}` | Not yet (demo) |
| Ask a question | `POST /ask` | Not yet (demo) |

Trails (the cards on the home page) and chat history are not stored on the server. They
live in the browser's `localStorage` under the key `ra.notebooks.v1`. They are private to
one browser and do not follow a student to another device.

## Project layout

```
frontend/
  index.html            page shell, fonts, early theme script
  vite.config.js        dev server, /api proxy, demo or live switch
  public/               favicon
  src/
    main.jsx            app entry
    App.jsx             routes: "/" (Home) and "/n/:id" (a trail)
    config.js           product name, tagline, how many trails to list
    api.js              ALL data access (see below)
    styles.css          all styles, light and dark themes via CSS variables
    pages/
      Home.jsx          landing page: topic box, upload, recent trails
      NotebookPage.jsx  one trail: sources, search, chat, citations
    components/
      Brand.jsx         logo and product name
      Sidebar.jsx       sources list (collapsible on desktop, drawer on phones)
      SearchPanel.jsx   find papers, add them, "Skip to chat" / "Ask questions"
      Chat.jsx          messages, loading, "no answer found", ask box
      CitationPanel.jsx excerpt, section and pages for a citation
      NotebookCard.jsx  a trail card with rename and delete
      Toast.jsx         small messages with an optional Undo
      theme.jsx         light and dark switch (follows the OS until the user picks)
    hooks/useDropZone.js  drag and drop for PDFs
    lib/                  small helpers (files, time)
```

### `api.js` is the only place that fetches

Components never call the network directly. To connect a feature to the backend, change
its function in `api.js`. The shapes the UI expects are described in the comment at the
top of that file.

## Words we use

- **Trail**: one research session (shown as a card on the home page). In the code it is
  still called "notebook" in names such as `NotebookPage` and `api.notebooks`.
- **Source**: a paper in a trail. It is either "Yours" (uploaded) or "Found" (from search).
- **Excerpt**: the passage from a source that an answer is based on.

## Behaviour worth knowing

- The sources sidebar always opens expanded. Only the student collapses it.
- On the search page, "Skip to chat" shows only while no paper has been added. After the
  first paper is added, a bottom bar ("N papers added", "Ask questions") replaces it.
- The Ask button is off until at least one ticked source is ready, and the hint under the
  box says why.
- Only PDFs are accepted. Other files are skipped with a notice.
- Demo mode only: a paper found in search with "fail" in its title shows the failed-paper
  state. Uploaded files never fail in demo mode.

## Still to do

- Connect upload, ingest, status and ask to the backend.
- Keep uploaded files in memory while the page is open, so "Try again" on a failed upload
  can send the file again. After a reload, a failed upload has to be added again.
- Show the backend's error messages (password-protected PDF, too many pages, file too large).
- Turn the answer text with `[1]`, `[2]` markers from `/ask` into citation numbers.
- A phone check of every screen at about 400px wide.
- Login for real users (the backend currently uses one token per user).
