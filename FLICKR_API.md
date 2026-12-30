# Flickr API Coverage

Which Flickr API methods exist, which ones this project calls, and where.
For the tools themselves (parameters, behaviour) see [TOOLS.md](TOOLS.md).

**58 of the 219 methods** in [Flickr's method index](https://www.flickr.com/services/api/)
are implemented, plus 2 that the index does not list (`flickr.contacts.add` and
`flickr.contacts.remove`). Checked against the index and the code on 2026-12-30.

"Implemented" means the code calls the method. Not every parameter is exposed.

## Contents

- [How calls are made](#how-calls-are-made)
- [Coverage by group](#coverage-by-group)
- [Implemented methods](#implemented-methods)
- [Not implemented](#not-implemented)
- [Candidates to add next](#candidates-to-add-next)
- [Adding a method](#adding-a-method)

## How calls are made

Every REST call goes through `scripts/flickr_api.py`:

| Aspect | Behaviour |
|---|---|
| Endpoint | `https://api.flickr.com/services/rest/`, JSON responses |
| Helpers | `_api_get()` for reads, `_api_post()` for writes |
| Auth | OAuth 1.0a, signed with HMAC-SHA1 in `_sign()`, using the current user's token |
| Permission | Login requests `perms=write`. Methods that need `delete` permission, such as `flickr.photos.delete`, would require changing this and logging in again |
| Retries | Up to 3 attempts on network errors, timeouts, HTTP 429 (honours `Retry-After`), and HTTP 5xx |
| Errors | A Flickr `stat: fail` response raises `FlickrAPIError` with the numeric `code` |
| Cache | Reads are cached per user for `FLICKR_CACHE_TTL` seconds (default 300). A write clears cached reads that share an ID with it. Group membership reads pass `fresh=True` to skip the cache |
| Timeout | `FLICKR_HTTP_TIMEOUT` seconds (default 30) |

Login itself uses the `request_token`, `authorize`, and `access_token` endpoints
under `https://www.flickr.com/services/oauth/`, not `flickr.auth.*` methods.

## Coverage by group

Counts cover indexed methods only.

| Group | Implemented | Available |
|---|---:|---:|
| `activity` | 1 | 2 |
| `contacts` | 2 | 4 |
| `favorites` | 3 | 5 |
| `galleries` | 5 | 10 |
| `groups` | 4 | 5 |
| `groups.pools` | 3 | 5 |
| `people` | 6 | 10 |
| `photos` | 15 | 27 |
| `photos.comments` | 3 | 5 |
| `photos.geo` | 2 | 9 |
| `photos.people` | 3 | 5 |
| `photosets` | 9 | 14 |
| `stats` | 2 | 16 |
| **Total** | **58** | **219** |

Every other group has no coverage; see [Not implemented](#not-implemented).

## Implemented methods

✍️ marks methods that change data on Flickr. "Workbench" means the web app calls
the method directly, through `scripts/webapi.py`. "Sync" means the scripts that
fill the local SQLite cache.

### `flickr.activity`

| Method | Write | Used by |
|---|:---:|---|
| [`userPhotos`](https://www.flickr.com/services/api/flickr.activity.userPhotos.html) |  | `get_recent_activity`, `get_unreplied_comments` |

### `flickr.contacts`

| Method | Write | Used by |
|---|:---:|---|
| `add` | ✍️ | `follow_contact` (**not in Flickr's method index**, see below) |
| [`getList`](https://www.flickr.com/services/api/flickr.contacts.getList.html) |  | Contacts sync |
| [`getPublicList`](https://www.flickr.com/services/api/flickr.contacts.getPublicList.html) |  | `get_person_info` |
| `remove` | ✍️ | `unfollow_contact` (**not in Flickr's method index**, see below) |

`add` and `remove` have no page in Flickr's documentation, so they could change
or stop working without notice. If either call fails, the tool returns the
person's profile URL so you can follow or unfollow them by hand.

### `flickr.favorites`

| Method | Write | Used by |
|---|:---:|---|
| [`add`](https://www.flickr.com/services/api/flickr.favorites.add.html) | ✍️ | `fave_photo`, Workbench |
| [`getList`](https://www.flickr.com/services/api/flickr.favorites.getList.html) |  | `get_faves` |
| [`remove`](https://www.flickr.com/services/api/flickr.favorites.remove.html) | ✍️ | `remove_fave` |

### `flickr.galleries`

| Method | Write | Used by |
|---|:---:|---|
| [`addPhoto`](https://www.flickr.com/services/api/flickr.galleries.addPhoto.html) | ✍️ | `add_to_gallery` |
| [`create`](https://www.flickr.com/services/api/flickr.galleries.create.html) | ✍️ | `create_gallery` |
| [`getInfo`](https://www.flickr.com/services/api/flickr.galleries.getInfo.html) |  | Chat approval previews only (no MCP tool) |
| [`getList`](https://www.flickr.com/services/api/flickr.galleries.getList.html) |  | `get_galleries` |
| [`getPhotos`](https://www.flickr.com/services/api/flickr.galleries.getPhotos.html) |  | `get_gallery_photos` |

### `flickr.groups`

| Method | Write | Used by |
|---|:---:|---|
| [`getInfo`](https://www.flickr.com/services/api/flickr.groups.getInfo.html) |  | `get_group_info`, groups sync, Workbench |
| [`join`](https://www.flickr.com/services/api/flickr.groups.join.html) | ✍️ | `join_group` |
| [`leave`](https://www.flickr.com/services/api/flickr.groups.leave.html) | ✍️ | `leave_group` |
| [`search`](https://www.flickr.com/services/api/flickr.groups.search.html) |  | `search_all_groups`, Workbench |

### `flickr.groups.pools`

| Method | Write | Used by |
|---|:---:|---|
| [`add`](https://www.flickr.com/services/api/flickr.groups.pools.add.html) | ✍️ | `add_to_group`, group-add queue |
| [`getPhotos`](https://www.flickr.com/services/api/flickr.groups.pools.getPhotos.html) |  | `get_group_photos`, groups sync, Workbench |
| [`remove`](https://www.flickr.com/services/api/flickr.groups.pools.remove.html) | ✍️ | `remove_from_group` |

### `flickr.people`

| Method | Write | Used by |
|---|:---:|---|
| [`findByUsername`](https://www.flickr.com/services/api/flickr.people.findByUsername.html) |  | Resolves usernames to NSIDs for any tool that accepts either (`resolve_user_id`) |
| [`getGroups`](https://www.flickr.com/services/api/flickr.people.getGroups.html) |  | Groups sync |
| [`getInfo`](https://www.flickr.com/services/api/flickr.people.getInfo.html) |  | `get_person_info`, `follow_contact`, chat approval previews, Workbench |
| [`getPhotos`](https://www.flickr.com/services/api/flickr.people.getPhotos.html) |  | `get_user_photos`, `get_person_info`, full photo sync, Workbench |
| [`getPhotosOf`](https://www.flickr.com/services/api/flickr.people.getPhotosOf.html) |  | `get_photos_of_person` |
| [`getUploadStatus`](https://www.flickr.com/services/api/flickr.people.getUploadStatus.html) |  | `get_upload_status` |

### `flickr.photos`

| Method | Write | Used by |
|---|:---:|---|
| [`getAllContexts`](https://www.flickr.com/services/api/flickr.photos.getAllContexts.html) |  | `get_photo_contexts`, Workbench |
| [`getContactsPhotos`](https://www.flickr.com/services/api/flickr.photos.getContactsPhotos.html) |  | `get_contact_uploads` |
| [`getExif`](https://www.flickr.com/services/api/flickr.photos.getExif.html) |  | `get_exif` |
| [`getFavorites`](https://www.flickr.com/services/api/flickr.photos.getFavorites.html) |  | `get_photo_faves`, `get_photo`, engagement sync, Workbench |
| [`getInfo`](https://www.flickr.com/services/api/flickr.photos.getInfo.html) |  | `get_photo`, `update_photo`, `fetch_photo_image`, Workbench |
| [`getPopular`](https://www.flickr.com/services/api/flickr.photos.getPopular.html) |  | `get_popular_photos` |
| [`getSizes`](https://www.flickr.com/services/api/flickr.photos.getSizes.html) |  | `get_photo`, `fetch_photo_image`, Workbench |
| [`recentlyUpdated`](https://www.flickr.com/services/api/flickr.photos.recentlyUpdated.html) |  | Incremental photo sync |
| [`search`](https://www.flickr.com/services/api/flickr.photos.search.html) |  | Backfill sync and Workbench search (the `search_photos` tool reads the local cache instead) |
| [`setContentType`](https://www.flickr.com/services/api/flickr.photos.setContentType.html) | ✍️ | `set_content_type` |
| [`setDates`](https://www.flickr.com/services/api/flickr.photos.setDates.html) | ✍️ | `set_dates`, publish queue |
| [`setMeta`](https://www.flickr.com/services/api/flickr.photos.setMeta.html) | ✍️ | `update_photo` |
| [`setPerms`](https://www.flickr.com/services/api/flickr.photos.setPerms.html) | ✍️ | `set_visibility`, publish queue |
| [`setSafetyLevel`](https://www.flickr.com/services/api/flickr.photos.setSafetyLevel.html) | ✍️ | `set_safety_level` |
| [`setTags`](https://www.flickr.com/services/api/flickr.photos.setTags.html) | ✍️ | `update_photo` |

### `flickr.photos.comments`

| Method | Write | Used by |
|---|:---:|---|
| [`addComment`](https://www.flickr.com/services/api/flickr.photos.comments.addComment.html) | ✍️ | `add_comment`, Workbench |
| [`deleteComment`](https://www.flickr.com/services/api/flickr.photos.comments.deleteComment.html) | ✍️ | `delete_comment` |
| [`getList`](https://www.flickr.com/services/api/flickr.photos.comments.getList.html) |  | `get_photo_comments`, `get_unreplied_comments`, engagement sync |

### `flickr.photos.geo`

| Method | Write | Used by |
|---|:---:|---|
| [`removeLocation`](https://www.flickr.com/services/api/flickr.photos.geo.removeLocation.html) | ✍️ | `remove_location` |
| [`setLocation`](https://www.flickr.com/services/api/flickr.photos.geo.setLocation.html) | ✍️ | `set_location` |

### `flickr.photos.people`

| Method | Write | Used by |
|---|:---:|---|
| [`add`](https://www.flickr.com/services/api/flickr.photos.people.add.html) | ✍️ | `add_person_to_photo` |
| [`delete`](https://www.flickr.com/services/api/flickr.photos.people.delete.html) | ✍️ | `remove_person_from_photo` |
| [`getList`](https://www.flickr.com/services/api/flickr.photos.people.getList.html) |  | `get_photo_people` |

### `flickr.photosets`

| Method | Write | Used by |
|---|:---:|---|
| [`addPhoto`](https://www.flickr.com/services/api/flickr.photosets.addPhoto.html) | ✍️ | `add_to_album` |
| [`create`](https://www.flickr.com/services/api/flickr.photosets.create.html) | ✍️ | `create_album` |
| [`delete`](https://www.flickr.com/services/api/flickr.photosets.delete.html) | ✍️ | `delete_album` |
| [`editMeta`](https://www.flickr.com/services/api/flickr.photosets.editMeta.html) | ✍️ | `edit_album` |
| [`getInfo`](https://www.flickr.com/services/api/flickr.photosets.getInfo.html) |  | `edit_album`, chat approval previews |
| [`getList`](https://www.flickr.com/services/api/flickr.photosets.getList.html) |  | Albums sync, Workbench |
| [`getPhotos`](https://www.flickr.com/services/api/flickr.photosets.getPhotos.html) |  | `get_album_photos`, Workbench |
| [`removePhoto`](https://www.flickr.com/services/api/flickr.photosets.removePhoto.html) | ✍️ | `remove_from_album` |
| [`setPrimaryPhoto`](https://www.flickr.com/services/api/flickr.photosets.setPrimaryPhoto.html) | ✍️ | `edit_album` |

### `flickr.stats`

| Method | Write | Used by |
|---|:---:|---|
| [`getPhotoStats`](https://www.flickr.com/services/api/flickr.stats.getPhotoStats.html) |  | `get_photo_stats` |
| [`getTotalViews`](https://www.flickr.com/services/api/flickr.stats.getTotalViews.html) |  | `get_photostream_stats` |

## Not implemented

### Groups with partial coverage

| Group | Missing methods |
|---|---|
| `activity` | `userComments` |
| `contacts` | `getListRecentlyUploaded`, `getTaggingSuggestions` |
| `favorites` | `getContext`, `getPublicList` |
| `galleries` | `editMeta`, `editPhoto`, `editPhotos`, `getListForPhoto`, `removePhoto` |
| `groups` | `joinRequest` |
| `groups.pools` | `getContext`, `getGroups` |
| `people` | `findByEmail`, `getLimits`, `getPublicGroups`, `getPublicPhotos` |
| `photos` | `addTags`, `delete`, `getContactsPublicPhotos`, `getContext`, `getCounts`, `getNotInSet`, `getPerms`, `getRecent`, `getUntagged`, `getWithGeoData`, `getWithoutGeoData`, `removeTag` |
| `photos.comments` | `editComment`, `getRecentForContacts` |
| `photos.geo` | `batchCorrectLocation`, `correctLocation`, `getLocation`, `getPerms`, `photosForLocation`, `setContext`, `setPerms` |
| `photos.people` | `deleteCoords`, `editCoords` |
| `photosets` | `editPhotos`, `getContext`, `orderSets`, `removePhotos`, `reorderPhotos` |
| `stats` | `getCollectionDomains`, `getCollectionReferrers`, `getCollectionStats`, `getCSVFiles`, `getMostPopularPhotoDateRange`, `getPhotoDomains`, `getPhotoReferrers`, `getPhotosetDomains`, `getPhotosetReferrers`, `getPhotosetStats`, `getPhotostreamDomains`, `getPhotostreamReferrers`, `getPhotostreamStats`, `getPopularPhotos` |

`update_photo` replaces the full tag list with `setTags`, which covers most uses
of `addTags` and `removeTag`.

### Groups with no coverage

| Group | Methods |
|---|---|
| `auth` | `checkToken`, `getFrob`, `getFullToken`, `getToken` |
| `auth.oauth` | `checkToken`, `getAccessToken` |
| `blogs` | `getList`, `getServices`, `postPhoto` |
| `cameras` | `getBrandModels`, `getBrands` |
| `collections` | `getInfo`, `getTree` |
| `commons` | `getInstitutions` |
| `groups.discuss.replies` | `add`, `delete`, `edit`, `getInfo`, `getList` |
| `groups.discuss.topics` | `add`, `getInfo`, `getList` |
| `groups.members` | `getList` |
| `interestingness` | `getList` |
| `machinetags` | `getNamespaces`, `getPairs`, `getPredicates`, `getRecentValues`, `getValues` |
| `panda` | `getList`, `getPhotos` |
| `photos.licenses` | `getInfo`, `setLicense`, `getLicenseHistory`, `getAvailable` |
| `photos.notes` | `add`, `delete`, `edit` |
| `photos.transform` | `rotate` |
| `photos.upload` | `checkTickets` |
| `photosets.comments` | `addComment`, `deleteComment`, `editComment`, `getList` |
| `places` | `find`, `findByLatLon`, `getChildrenWithPhotosPublic`, `getInfo`, `getInfoByUrl`, `getPlaceTypes`, `getShapeHistory`, `getTopPlacesList`, `placesForBoundingBox`, `placesForContacts`, `placesForTags`, `placesForUser`, `resolvePlaceId`, `resolvePlaceURL`, `tagsForPlace` |
| `prefs` | `getContentType`, `getGeoPerms`, `getHidden`, `getPrivacy`, `getSafetyLevel` |
| `profile` | `getProfile` |
| `push` | `getSubscriptions`, `getTopics`, `subscribe`, `unsubscribe` |
| `reflection` | `getMethodInfo`, `getMethods` |
| `tags` | `getClusterPhotos`, `getClusters`, `getHotList`, `getListPhoto`, `getListUser`, `getListUserPopular`, `getListUserRaw`, `getMostFrequentlyUsed`, `getRelated` |
| `test` | `echo`, `login`, `null` |
| `testimonials` | `addTestimonial`, `approveTestimonial`, `deleteTestimonial`, `editTestimonial`, `getAllTestimonialsAbout`, `getAllTestimonialsAboutBy`, `getAllTestimonialsBy`, `getPendingTestimonialsAbout`, `getPendingTestimonialsAboutBy`, `getPendingTestimonialsBy`, `getTestimonialsAbout`, `getTestimonialsAboutBy`, `getTestimonialsBy` |
| `urls` | `getGroup`, `getUserPhotos`, `getUserProfile`, `lookupGallery`, `lookupGroup`, `lookupUser` |

### APIs outside the method index

| API | Status |
|---|---|
| [Upload](https://www.flickr.com/services/api/upload.api.html) | Not implemented. The server manages photos already on Flickr |
| [Replace](https://www.flickr.com/services/api/replace.api.html) | Not implemented |
| [Feeds](https://www.flickr.com/services/feeds/) | Not used |

## Candidates to add next

Suggestions based on what the existing tools and workflows already do. None are planned
or in progress.

| Method | Why it would help |
|---|---|
| `galleries.removePhoto`, `galleries.editMeta` | Galleries can be created and added to, but not corrected |
| `photos.comments.editComment` | Fix a comment without deleting and reposting it |
| `photos.addTags`, `photos.removeTag` | Change one tag without resending the title, description, and every tag |
| `photos.getNotInSet` | Find photos that are in no album, live from Flickr |
| `groups.joinRequest` | Ask to join groups that `groups.join` cannot join directly |
| `stats.getPhotoReferrers`, `stats.getPhotostreamReferrers` | Show where views come from, not only how many there are |
| `photos.licenses.setLicense` | Licenses cannot currently be changed |
| `photosets.reorderPhotos`, `photosets.orderSets` | Album and photo order cannot currently be changed |

## Adding a method

1. Call it with `_api_get()` or `_api_post()` from the matching module in `scripts/tools/`.
2. Add the tool definition and handler there. If it changes data, also add it to
   `WRITE_TOOLS` so the chat agent asks for approval.
3. Add tests, then update [TOOLS.md](TOOLS.md) and this file.

To list every method the code mentions (comments and docstrings included):

```bash
grep -rhoE "flickr(\.[a-zA-Z]+){2,}" scripts --include=*.py | sort -u
```
