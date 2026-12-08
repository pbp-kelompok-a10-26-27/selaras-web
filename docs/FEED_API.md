# Community Feed API

The DRF Feed API is mounted under `/api/v1/feed/` and returns JSON for mobile
and other clients.

## List posts

`GET /api/v1/feed/posts/` is public and returns the newest posts first. It accepts:

| Parameter | Default | Description |
|---|---:|---|
| `page` | `1` | Page number; must be a positive integer. |
| `per_page` | `10` | Items per page; must be between 1 and 50. |
| `mine` | — | Set to `true` to list only the authenticated user's posts. For anonymous requests, this returns an empty list. |
| `challenge_id` | — | Filter by a positive challenge ID. |

A successful response uses this shape:

```json
{
  "data": [
    {
      "id": "0b7c5a52-3f0e-4d1e-9a53-6d9a3f1c2b10",
      "content": "Progress update",
      "image_url": null,
      "images": [],
      "author": {"id": "user-id", "name": "User"},
      "challenge": null,
      "like_count": 3,
      "comment_count": 1,
      "liked_by_me": false,
      "is_owner": false,
      "created_at": "2026-11-20T10:00:00+00:00",
      "updated_at": "2026-11-20T10:00:00+00:00"
    }
  ],
  "meta": {
    "page": 1,
    "per_page": 10,
    "total_items": 1,
    "total_pages": 1
  }
}
```

For anonymous requests, `liked_by_me` and `is_owner` are always false. Authenticated
requests receive values for the current user.

## Authentication

`POST /api/v1/feed/auth/` accepts a JSON `username` and `password`, and returns a
DRF token for an eligible SELARAS user. Send it as
`Authorization: Token <token>` for write requests.
Use `POST /api/v1/feed/auth/logout/` with the same token to revoke it.

`POST /api/v1/feed/posts/` creates a post using multipart form data with a
required `content` field and optional photos (`images`, repeated; a single
`image` also works). The response lists every photo in `images`, with the first
one repeated in `image_url`. `POST` and `DELETE`
`/api/v1/feed/posts/{id}/like/` add or remove a like. `GET` and `POST`
`/api/v1/feed/posts/{id}/comments/` read or create comments. Reading posts and
comments is public; write operations require an authenticated user.
