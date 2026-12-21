# Third-party files served by the app

The dashboard runs offline, so the libraries its page needs are stored here and
served at `/vendor/`, not loaded from a CDN.

| File | Library | Version | SHA-256 |
| --- | --- | --- | --- |
| `chart.umd.min.js` | [Chart.js](https://www.chartjs.org) (MIT, see `chart.js-LICENSE.md`) | 4.6.3 | `aa7281a46b2bee72d57d87f710ff7d4e085b6c44681b0eb79556dd2513c96ea8` |

The file is `dist/chart.umd.min.js` from the npm package, unchanged. To update
it, download that file for the new version from
`https://registry.npmjs.org/chart.js/-/chart.js-<version>.tgz`, replace it
here, and update this table.
