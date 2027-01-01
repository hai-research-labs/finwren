# Logo and icons

The files that the site uses are in `src/finsight/static/brand/`. The other drawings are here.
All were drawn for FinWren; colours: Midnight Navy `#14283F`, FinWren Blue `#0B5CAD`,
Dark Mode Blue `#5AA2F0` and white. The drawings hold no fonts and no links to other files,
except `share.svg`, whose line of text needs the font Inter.

| File | Where it is used |
|---|---|
| `static/brand/logo.svg` `logo-dark.svg` | top of every page, on a light and a dark background |
| `static/brand/icon.svg` `favicon.ico` | browser tab: the bird alone, because the letters are too small to read there |
| `static/brand/bird.svg` `bird-dark.svg` | the help chat: the bird alone, cut out along its outline, on a light and a dark background |
| `static/brand/apple-touch-icon.png` | home screen of an iPhone or iPad |
| `static/brand/icon-192.png` `icon-512.png` | home screen of an Android phone; the smaller one also in AI assistants that show an icon for a connected service (MCP) |
| `static/brand/share.png` | the picture shown when a link to the site is shared, 1200 x 630 |
| `share.svg` | the drawing that `share.png` is made from |
| `banner.png` | top of the README, on light and dark: the middle of `share.svg` (from y = 149, 340 high) with round corners, at twice its size |
| `demo.gif` | README: two questions asked on the live site in a window of 1000 x 900. Record it again when the chat page changes |
| `app-icon.svg` `circle-icon.svg` | profile pictures: square, and round where a site cuts a circle |
| `compact-badge.svg` | a small mark on slides or documents |

## A new logo

Replace the files in `static/brand/` under the same names; no page and no code changes. The name
between `<title>` and `</title>` in `logo.svg` has to be the name that the picture spells. When it
differs from the setting `product_name`, the site writes the name as text and shares no picture,
so an old logo never stands beside a new name. Make `share.png` and `banner.png` again as well.
