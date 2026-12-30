# To do

Planned features, in no particular order.

## MCP tools

- [x] **Tag a person in a photo.** Already available: `add_person_to_photo`,
  `remove_person_from_photo` and `get_photo_people` (see [TOOLS.md](TOOLS.md)).
- [ ] **Upload a replacement photo.** Swap the image file of an existing photo,
  keeping its ID, title, comments and faves. Uses Flickr's
  [Replace API](https://www.flickr.com/services/api/replace.api.html), a
  separate upload endpoint that `flickr_api.py` doesn't support yet.
  - To decide: how the file reaches the server (a URL, or an upload in the
    Workbench), since MCP clients can't easily send large files.
- [ ] **Get the best-resolution photo.** Return the largest size
  `flickr.photos.getSizes` offers, the original if available, with its
  dimensions. `fetch_photo_image` isn't enough: it shrinks the image for
  viewing by the model.

## Workbench

- [ ] **Tag a person.** Add, show and remove people tags in the Photo Viewer,
  using the same Flickr calls as the MCP tools above.

## Server

- [ ] **Serve a high-res photo from an obscure URL.** A long, random link that
  returns the full-size image without signing in, to share or to hand to
  another tool.
  - Anyone with the link can see the photo, even a private one, so links should
    be unguessable, limited to one photo, able to expire, and revocable.
  - The link must be reachable from outside, which depends on the Tailscale or
    Cloudflare setup.
