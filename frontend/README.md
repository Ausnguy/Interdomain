# The site

React and Vite, no component library, no chart library. Fonts are bundled, so
the page talks to nobody but its own server.

- `src/sieve.js`, `src/components/Sieve.jsx`: the picture on the live page. One
  grain is a round number of real updates; the arithmetic is tested.
- `src/live.js`: the websocket, with resume.
- `src/format.js`: every phrase built from data.
- `src/styles.css`: all of the styling. Colours are the variables at the top,
  once for day and once for night.

`npm run dev` proxies `/v1` to `http://127.0.0.1:8000`; set `API_TARGET` to
change that.
