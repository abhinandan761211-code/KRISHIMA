import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { Post, PostDetailType, PostKind } from '../api/types'
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Input,
  QueryBody,
  SectionTitle,
  Select,
  Sheet,
} from '../components/ui'
import { PostHeader, PostImage, PostVideo } from '../components/PostMedia'
import { PostEditor } from '../components/PostEditor'
import { formatDateTime, titleCase } from '../lib/format'
import { useQuery } from '../lib/useQuery'

/** The Learn feed: published posts, with title search and category/language filters. */
export function LearnFeedPage() {
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('')
  const [language, setLanguage] = useState('')
  const [kind, setKind] = useState('')
  const [applied, setApplied] = useState({ q: '', category: '', language: '', kind: '' })
  const [openId, setOpenId] = useState<number | null>(null)

  const categories = useQuery(() => api.postCategories(), [])
  const languages = useQuery(() => api.postLanguages(), [])
  const feed = useQuery(
    () => api.feed({ ...applied, limit: 50 }),
    [applied.q, applied.category, applied.language, applied.kind],
  )
  const kindFilters: { value: string; label: string }[] = [
    { value: '', label: 'All' },
    { value: 'text', label: 'Text' },
    { value: 'photo', label: 'Photo' },
    { value: 'video', label: 'Video' },
  ]

  return (
    <div>
      <SectionTitle>Learn</SectionTitle>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          setApplied({ q, category, language, kind })
        }}
        className="mb-4 space-y-2"
      >
        <Input
          aria-label="Search titles"
          placeholder="Search posts by title…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <div className="grid grid-cols-[1fr_1fr_auto] gap-2">
          <Select aria-label="Category" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All topics</option>
            {(categories.data ?? []).map((c) => (
              <option key={c.slug} value={c.slug}>{c.label}</option>
            ))}
          </Select>
          <Select aria-label="Language" value={language} onChange={(e) => setLanguage(e.target.value)}>
            <option value="">Any language</option>
            {(languages.data ?? []).map((l) => (
              <option key={l.code} value={l.code}>{l.label}</option>
            ))}
          </Select>
          <Button type="submit">Search</Button>
        </div>
        <div className="flex gap-1 overflow-x-auto pb-1" role="group" aria-label="Post type">
          {kindFilters.map((f) => (
            <button
              type="button"
              key={f.value}
              onClick={() => {
                setKind(f.value)
                setApplied((prev) => ({ ...prev, kind: f.value }))
              }}
              aria-pressed={kind === f.value}
              className={`min-h-9 shrink-0 rounded-full px-3 text-sm font-medium ${kind === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-600 ring-1 ring-stone-200'
                }`}
            >
              {f.label}
            </button>
          ))}
        </div>
      </form>

      <QueryBody query={feed} loadingLabel="Loading the feed…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="Nothing here yet"
              description={
                applied.q || applied.category || applied.language || applied.kind
                  ? 'No published posts match those filters. Try clearing them.'
                  : 'No posts have been published yet. Share something from My Posts.'
              }
            />
          ) : (
            <ul className="space-y-3">
              {data.items.map((p) => (
                <li key={p.id}>
                  <button className="w-full text-left" onClick={() => setOpenId(p.id)}>
                    <Card className="hover:border-leaf-300">
                      <PostHeader post={p as Post} />
                      {p.kind === 'photo' ? (
                        <p className="line-clamp-2 text-sm text-stone-600">{p.caption}</p>
                      ) : p.kind === 'video' ? (
                        <p className="line-clamp-2 text-sm text-stone-600">{p.caption}</p>
                      ) : (
                        <p className="line-clamp-3 text-sm text-stone-600">{p.body}</p>
                      )}
                      <p className="mt-2 text-xs font-semibold text-leaf-700">
                        {p.kind === 'video'
                          ? '▶ Watch video'
                          : p.kind === 'photo'
                            ? '🖼 View photo'
                            : 'Read more'}{' '}
                        →
                      </p>
                    </Card>
                  </button>
                </li>
              ))}
            </ul>
          )
        }
      </QueryBody>

      <FeedPostSheet postId={openId} onClose={() => setOpenId(null)} />
    </div>
  )
}

/** A single published post with its inline player. */
function FeedPostSheet({ postId, onClose }: { postId: number | null; onClose: () => void }) {
  const post = useQuery(
    () => (postId ? api.postDetail(postId) : Promise.resolve(null)),
    [postId],
  )
  if (!postId) return null

  return (
    <Sheet open onClose={onClose} title="Post">
      {post.loading && <p className="py-6 text-center text-sm text-stone-500">Loading post…</p>}
      {post.error && <ErrorBanner message={post.error.userMessage} onRetry={post.reload} />}
      {post.data && (
        <div>
          <PostHeader post={post.data} />
          {post.data.kind === 'video' ? (
            <>
              <PostVideo post={post.data} />
              <p className="mt-2 whitespace-pre-wrap text-sm text-stone-700">{post.data.caption}</p>
            </>
          ) : post.data.kind === 'photo' ? (
            <>
              <PostImage post={post.data} />
              <p className="mt-2 whitespace-pre-wrap text-sm text-stone-700">{post.data.caption}</p>
            </>
          ) : (
            <p className="whitespace-pre-wrap text-sm text-stone-700">{post.data.body}</p>
          )}
        </div>
      )}
    </Sheet>
  )
}

/** My Posts: create, edit, preview, publish and unpublish your own posts. */
export function MyPostsPage({ onCountChange }: { onCountChange?: () => void }) {
  const [status, setStatus] = useState('')
  const [editing, setEditing] = useState<PostDetailType | 'new' | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const posts = useQuery(() => api.myPosts({ status: status || undefined }), [status])
  const categories = useQuery(() => api.postCategories(), [])
  const languages = useQuery(() => api.postLanguages(), [])

  const filters = [
    { value: '', label: 'All' },
    { value: 'draft', label: 'Drafts' },
    { value: 'published', label: 'Published' },
  ]

  async function togglePublish(post: { id: number; status: string }) {
    setBusy(post.id)
    setError(null)
    setNotice(null)
    try {
      if (post.status === 'published') {
        await api.unpublishPost(post.id)
        setNotice('Post unpublished — it is no longer in the Learn feed.')
      } else {
        await api.publishPost(post.id)
        setNotice('Post published to the Learn feed.')
      }
      posts.reload()
      onCountChange?.()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(err.detail)
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Action failed.')
      }
    } finally {
      setBusy(null)
    }
  }

  async function openPost(post: { id: number } | 'new') {
    if (post === 'new') {
      setEditing('new')
      return
    }
    try {
      // Fetch the author view so verified media gets a preview link.
      const detail = await api.postDetail(post.id, { preview: true })
      setEditing(detail)
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not open the post.')
    }
  }

  return (
    <div>
      <SectionTitle action={<Button onClick={() => void openPost('new')}>+ New post</Button>}>
        My posts
      </SectionTitle>

      <div className="-mx-1 mb-4 flex gap-1 overflow-x-auto px-1 pb-1">
        {filters.map((f) => (
          <button
            key={f.value}
            onClick={() => setStatus(f.value)}
            aria-pressed={status === f.value}
            className={`min-h-9 shrink-0 rounded-full px-3 text-sm font-medium ${status === f.value ? 'bg-leaf-600 text-white' : 'bg-white text-stone-600 ring-1 ring-stone-200'
              }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {notice && (
        <div role="status" className="mb-3 rounded-lg border border-leaf-200 bg-leaf-50 p-3 text-sm text-leaf-800">
          {notice}
        </div>
      )}
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      <QueryBody query={posts} loadingLabel="Loading your posts…">
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No posts yet"
              description="Share a farming tip, upload a photo, or record a short video to teach something useful."
              action={<Button onClick={() => void openPost('new')}>Write your first post</Button>}
            />
          ) : (
            <ul className="space-y-3">
              {data.items.map((p) => (
                <li key={p.id}>
                  <Card>
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-bold leading-snug text-stone-900">{p.title}</p>
                        <p className="text-xs text-stone-500">
                          {titleCase(p.category.replace(/_/g, ' '))} · {p.language.toUpperCase()} ·{' '}
                          {p.kind === 'video' ? 'Video' : p.kind === 'photo' ? 'Photo' : 'Text'}
                        </p>
                      </div>
                      <span
                        className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-semibold ${p.status === 'published'
                            ? 'bg-leaf-100 text-leaf-800'
                            : 'bg-amber-100 text-amber-800'
                          }`}
                      >
                        {titleCase(p.status)}
                      </span>
                    </div>
                    {(p.kind === 'video' || p.kind === 'photo') && p.status === 'draft' && (
                      <p
                        className={`mt-1.5 text-xs font-medium ${p.upload_status === 'ready' ? 'text-leaf-700' : 'text-amber-700'
                          }`}
                      >
                        {p.upload_status === 'ready'
                          ? `✓ ${titleCase(p.kind)} verified — ready to publish`
                          : p.upload_status === 'rejected'
                            ? `${titleCase(p.kind)} rejected — upload again`
                            : `${titleCase(p.kind)} not uploaded yet`}
                      </p>
                    )}
                    <p className="mt-1 text-xs text-stone-400">
                      {p.published_at ? `Published ${formatDateTime(p.published_at)}` : 'Draft'}
                    </p>
                    <div className="mt-3 flex gap-2">
                      <Button variant="secondary" className="flex-1" onClick={() => void openPost(p)}>
                        Edit
                      </Button>
                      <Button
                        className="flex-1"
                        variant={p.status === 'published' ? 'secondary' : 'primary'}
                        disabled={busy === p.id || ((p.kind === 'video' || p.kind === 'photo') && p.upload_status !== 'ready' && p.status === 'draft')}
                        onClick={() => void togglePublish(p)}
                      >
                        {busy === p.id
                          ? 'Working…'
                          : p.status === 'published'
                            ? 'Unpublish'
                            : (p.kind === 'video' || p.kind === 'photo') && p.upload_status !== 'ready'
                              ? `Verify ${p.kind} first`
                              : 'Publish'}
                      </Button>
                    </div>
                  </Card>
                </li>
              ))}
            </ul>
          )
        }
      </QueryBody>

      <PostEditor
        post={editing}
        categories={categories.data ?? []}
        languages={languages.data ?? []}
        onClose={() => setEditing(null)}
        onSaved={(msg) => {
          setNotice(msg)
          posts.reload()
          onCountChange?.()
          // Keep the editor open so the author can publish right after uploading.
          if (msg.startsWith('Draft saved')) setEditing(null)
        }}
      />
    </div>
  )
}

export type { PostKind }
