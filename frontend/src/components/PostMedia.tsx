import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Post, PostDetailType } from '../api/types'
import { Loading } from './ui'
import { formatDateTime, titleCase } from '../lib/format'

/**
 * Inline video player.
 *
 * The `<video>` element with `controls` gives play, pause, and seek natively. The
 * playback URL is a short-lived signed link fetched when the player mounts, so an
 * unpublish stops new links from being issued (existing ones expire on their TTL).
 */
export function PostVideo({
  post,
  autoLoad = true,
}: {
  post: PostDetailType
  autoLoad?: boolean
}) {
  const [url, setUrl] = useState<string | null>(post.playback_url ?? null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  async function load() {
    setLoading(true)
    setError(null)
    try {
      const fresh = await api.playbackUrl(post.id)
      if (!fresh.playback_url) {
        setError('Playback is not available for this post.')
      } else {
        setUrl(fresh.playback_url)
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === 'notfound') {
        setError('This post is no longer available for playback.')
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Could not load the video.')
      }
    } finally {
      setLoading(false)
    }
  }

  if (error) {
    return (
      <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
        <p>{error}</p>
        <button className="mt-2 font-semibold underline" onClick={load}>
          Try again
        </button>
      </div>
    )
  }

  if (!url) {
    return autoLoad ? (
      <button
        onClick={load}
        disabled={loading}
        className="flex min-h-32 w-full items-center justify-center rounded-lg bg-stone-900 text-sm font-semibold text-white"
      >
        {loading ? <Loading label="Preparing video…" /> : '▶ Load video'}
      </button>
    ) : (
      <Loading label="Preparing video…" />
    )
  }

  return (
    <video
      src={url}
      controls
      playsInline
      preload="metadata"
      className="w-full rounded-lg bg-black"
      data-testid="post-video"
    >
      Your browser cannot play this video.
    </video>
  )
}

export function PostImage({
  post,
  autoLoad = true,
}: {
  post: PostDetailType
  autoLoad?: boolean
}) {
  const [url, setUrl] = useState<string | null>(post.image_url ?? null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  async function load() {
    setLoading(true)
    setError(null)
    try {
      const fresh = await api.imageUrl(post.id)
      if (!fresh.image_url) {
        setError('This photo is not available.')
      } else {
        setUrl(fresh.image_url)
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === 'notfound') {
        setError('This post is no longer available.')
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Could not load the photo.')
      }
    } finally {
      setLoading(false)
    }
  }

  if (error) {
    return (
      <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
        <p>{error}</p>
        <button className="mt-2 font-semibold underline" onClick={load}>
          Try again
        </button>
      </div>
    )
  }

  if (!url) {
    return autoLoad ? (
      <button
        onClick={load}
        disabled={loading}
        className="flex min-h-32 w-full items-center justify-center rounded-lg bg-stone-200 text-sm font-semibold text-stone-700"
      >
        {loading ? <Loading label="Loading photo…" /> : '🖼 Show photo'}
      </button>
    ) : (
      <Loading label="Loading photo…" />
    )
  }

  return (
    <img
      src={url}
      alt={post.caption ?? post.title}
      loading="lazy"
      className="w-full rounded-lg bg-stone-100 object-cover"
      data-testid="post-image"
    />
  )
}

export function PostHeader({ post }: { post: Post }) {
  return (
    <div className="mb-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="rounded-full bg-leaf-100 px-2 py-0.5 text-[11px] font-semibold text-leaf-800">
          {titleCase(post.category.replace(/_/g, ' '))}
        </span>
        <span className="rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-semibold text-stone-700">
          {post.language.toUpperCase()}
        </span>
        {post.kind === 'video' && (
          <span className="rounded-full bg-indigo-100 px-2 py-0.5 text-[11px] font-semibold text-indigo-800">
            Video
          </span>
        )}
        {post.kind === 'photo' && (
          <span className="rounded-full bg-teal-100 px-2 py-0.5 text-[11px] font-semibold text-teal-800">
            Photo
          </span>
        )}
        {post.status === 'draft' && (
          <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
            Draft
          </span>
        )}
      </div>
      <h3 className="mt-1.5 text-base font-bold leading-snug text-stone-900">{post.title}</h3>
      <p className="text-xs text-stone-500">
        {post.published_at ? formatDateTime(post.published_at) : 'Not published'}
        {post.author_id ? ` · author #${post.author_id}` : ''}
      </p>
    </div>
  )
}
