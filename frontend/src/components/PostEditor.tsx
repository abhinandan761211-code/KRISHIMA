import { useState } from 'react'
import { api, ApiError, uploadImage, uploadVideo } from '../api/client'
import type { CategoryOption, LanguageOption, PostDetailType, PostKind, UploadStatus } from '../api/types'
import { Button, ErrorBanner, Field, Input, Sheet } from './ui'
import { PostHeader, PostImage, PostVideo } from './PostMedia'

const VIDEO_MAX_BYTES = 25 * 1024 * 1024
// Photo limit (8 MB) mirrors the backend default (`POST_PHOTO_MAX_BYTES`). The server
// re-checks the real size and sniffs the bytes, so this is only a fast client-side guard.
const PHOTO_MAX_BYTES = 8 * 1024 * 1024
const PHOTO_MIMES = ['image/jpeg', 'image/png', 'image/webp'] as const

const KIND_LABEL: Record<PostKind, string> = {
  text: 'Text post',
  video: 'Video post',
  photo: 'Photo post',
}

type Stage = 'edit' | 'uploading' | 'verifying' | 'ready'

/**
 * Create/edit a post, upload its media (video or photo), and publish it.
 *
 * Text posts publish directly. Video and photo posts follow the same signed two-step
 * flow: create/keep the draft -> request a signed upload URL -> PUT the file straight to
 * Supabase Storage (with progress) -> ask the API to verify it -> publish. Publishing is
 * refused by the API until verification succeeds, and the UI mirrors that by disabling
 * the button. A failed upload/verify leaves the draft saved and retryable.
 */
export function PostEditor({
  post,
  categories,
  languages,
  onClose,
  onSaved,
}: {
  post: PostDetailType | 'new' | null
  categories: CategoryOption[]
  languages: LanguageOption[]
  onClose: () => void
  onSaved: (message: string) => void
}) {
  const isNew = post === 'new'
  const existing = post && post !== 'new' ? post : null

  const [kind, setKind] = useState<PostKind>(existing?.kind ?? 'text')
  const [title, setTitle] = useState(existing?.title ?? '')
  const [category, setCategory] = useState(existing?.category ?? categories[0]?.slug ?? 'soil_health')
  const [language, setLanguage] = useState(existing?.language ?? 'en')
  const [body, setBody] = useState(existing?.body ?? '')
  const [caption, setCaption] = useState(existing?.caption ?? '')

  const [current, setCurrent] = useState<PostDetailType | null>(existing)
  const [stage, setStage] = useState<Stage>(
    existing?.upload_status === 'ready' ? 'ready' : 'edit',
  )
  const [progress, setProgress] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  // The sheet stays mounted between openings, so re-seed the form whenever a
  // different post is opened. Without this, editing a video post after a text post
  // kept the old ``kind`` and showed the wrong fields.
  const formKey = post === 'new' ? 'new' : existing ? String(existing.id) : null
  const [loadedKey, setLoadedKey] = useState(formKey)
  if (formKey !== loadedKey) {
    setLoadedKey(formKey)
    setKind(existing?.kind ?? 'text')
    setTitle(existing?.title ?? '')
    setCategory(existing?.category ?? categories[0]?.slug ?? 'soil_health')
    setLanguage(existing?.language ?? 'en')
    setBody(existing?.body ?? '')
    setCaption(existing?.caption ?? '')
    setCurrent(existing)
    setStage(existing?.upload_status === 'ready' ? 'ready' : 'edit')
    setProgress(0)
    setError(null)
  }

  if (!post) return null

  const verified = current?.upload_status === 'ready'
  const isMedia = kind === 'video' || kind === 'photo'
  const canPublish = kind === 'text' || verified

  /** Persist the draft fields, returning the saved post. */
  async function saveFields(): Promise<PostDetailType> {
    if (isNew || !current) {
      return api.createPost({
        kind,
        title,
        category,
        language,
        body: kind === 'text' ? body : null,
        caption: isMedia ? caption : null,
      })
    }
    return api.updatePost(current.id, {
      title,
      category,
      language,
      ...(kind === 'text' ? { body } : { caption }),
    })
  }

  async function handleSaveDraft() {
    setError(null)
    setBusy(true)
    try {
      const saved = await saveFields()
      setCurrent(saved)
      onSaved('Draft saved.')
    } catch (err) {
      setError(err instanceof ApiError ? err.userMessage : 'Could not save the draft.')
    } finally {
      setBusy(false)
    }
  }

  /** Shared two-step upload+verify for both media kinds. */
  async function uploadAndVerify(
    file: File,
    requestTicket: (id: number) => Promise<{ upload_url: string }>,
    verify: (id: number) => Promise<{ upload_status: UploadStatus; size_bytes: number | null }>,
    put: (url: string, file: File, onProgress: (p: number) => void) => Promise<void>,
    successMessage: string,
  ) {
    setBusy(true)
    try {
      // 1. Make sure the post exists so the server can generate its path.
      const saved = current ?? (await saveFields())
      setCurrent(saved)

      // 2. Signed upload URL (server picks the path).
      const ticket = await requestTicket(saved.id)

      // 3. Upload directly to Supabase Storage, showing progress.
      setStage('uploading')
      setProgress(0)
      await put(ticket.upload_url, file, setProgress)

      // 4. Ask the API to verify size/format before it can be published.
      setStage('verifying')
      const verifiedPost = await verify(saved.id)
      setStage('ready')
      setCurrent({
        ...saved,
        upload_status: verifiedPost.upload_status,
        size_bytes: verifiedPost.size_bytes,
      })
      onSaved(successMessage)
    } catch (err) {
      // Back to the saved draft so the author can retry the upload.
      setStage('edit')
      if (err instanceof ApiError) {
        setError(err.userMessage)
      } else {
        setError(err instanceof Error ? err.message : 'Upload failed.')
      }
    } finally {
      setBusy(false)
    }
  }

  async function handleVideoFile(file: File) {
    setError(null)
    if (file.type !== 'video/mp4') {
      setError('Please choose an MP4 video (video/mp4).')
      return
    }
    if (file.size > VIDEO_MAX_BYTES) {
      setError(`That file is ${(file.size / (1024 * 1024)).toFixed(1)} MB. The limit is 25 MB.`)
      return
    }
    await uploadAndVerify(
      file,
      api.videoUploadUrl,
      api.verifyVideo,
      uploadVideo,
      'Video uploaded and verified. You can publish now.',
    )
  }

  async function handlePhotoFile(file: File) {
    setError(null)
    if (!PHOTO_MIMES.includes(file.type as (typeof PHOTO_MIMES)[number])) {
      setError('Please choose a JPEG, PNG or WebP image.')
      return
    }
    if (file.size > PHOTO_MAX_BYTES) {
      setError(`That image is ${(file.size / (1024 * 1024)).toFixed(1)} MB. The limit is 8 MB.`)
      return
    }
    await uploadAndVerify(
      file,
      api.photoUploadUrl,
      api.verifyPhoto,
      uploadImage,
      'Photo uploaded and verified. You can publish now.',
    )
  }

  async function handlePublish() {
    setError(null)
    setBusy(true)
    try {
      const saved = current ?? (await saveFields())
      setCurrent(saved)
      const published = await api.publishPost(saved.id)
      setCurrent(published)
      onSaved('Post published to the Learn feed.')
    } catch (err) {
      if (err instanceof ApiError && err.code === 'conflict') {
        setError(err.detail)
      } else {
        setError(err instanceof ApiError ? err.userMessage : 'Could not publish.')
      }
    } finally {
      setBusy(false)
    }
  }

  const mediaLabel = kind === 'photo' ? 'Photo' : 'Video'
  const verifiedLabel = kind === 'photo' ? '✓ Photo uploaded and verified' : '✓ Video uploaded and verified'

  return (
    <Sheet open onClose={onClose} title={isNew ? 'New post' : 'Edit post'}>
      {error && <ErrorBanner message={error} onDismiss={() => setError(null)} />}

      {current && (
        <div className="mb-4 rounded-lg border border-stone-200 p-3">
          <p className="mb-2 text-[11px] uppercase tracking-wide text-stone-400">Preview</p>
          <PostHeader post={current} />
          {current.kind === 'video' ? (
            <>
              <PostVideo post={current} />
              <p className="mt-1 text-sm text-stone-700">{current.caption}</p>
            </>
          ) : current.kind === 'photo' ? (
            <>
              <PostImage post={current} />
              <p className="mt-1 text-sm text-stone-700">{current.caption}</p>
            </>
          ) : (
            <p className="whitespace-pre-wrap text-sm text-stone-700">{current.body}</p>
          )}
        </div>
      )}

      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          void handleSaveDraft()
        }}
      >
        {isNew && (
          <div className="grid grid-cols-3 gap-1 rounded-lg bg-stone-200 p-1">
            {(['text', 'video', 'photo'] as PostKind[]).map((k) => (
              <button
                type="button"
                key={k}
                onClick={() => setKind(k)}
                aria-pressed={kind === k}
                className={`min-h-9 rounded-md text-sm font-semibold ${kind === k ? 'bg-white text-leaf-800 shadow-sm' : 'text-stone-600'
                  }`}
              >
                {KIND_LABEL[k]}
              </button>
            ))}
          </div>
        )}

        <Field label="Title">
          <Input required minLength={3} value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>

        <div className="grid grid-cols-2 gap-2">
          <Field label="Category">
            <select
              className="block w-full min-h-11 rounded-lg border border-stone-300 px-3 py-2"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              {categories.map((c) => (
                <option key={c.slug} value={c.slug}>{c.label}</option>
              ))}
            </select>
          </Field>
          <Field label="Language">
            <select
              className="block w-full min-h-11 rounded-lg border border-stone-300 px-3 py-2"
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
            >
              {languages.map((l) => (
                <option key={l.code} value={l.code}>{l.label}</option>
              ))}
            </select>
          </Field>
        </div>

        {kind === 'text' ? (
          <Field label="Body">
            <textarea
              required
              rows={5}
              value={body}
              onChange={(e) => setBody(e.target.value)}
              placeholder="Share what you learned on the farm…"
              className="block w-full rounded-lg border border-stone-300 px-3 py-2 text-base"
            />
          </Field>
        ) : (
          <>
            <Field label="Caption">
              <textarea
                required
                rows={3}
                value={caption}
                onChange={(e) => setCaption(e.target.value)}
                placeholder={kind === 'photo' ? 'Describe the photo…' : 'Describe the video…'}
                className="block w-full rounded-lg border border-stone-300 px-3 py-2 text-base"
              />
            </Field>

            <div className="rounded-lg border border-stone-200 p-3">
              <p className="text-sm font-semibold text-stone-800">
                {kind === 'photo' ? 'Photo (JPEG, PNG or WebP, max 8 MB)' : 'Video (MP4, max 25 MB)'}
              </p>
              <input
                type="file"
                accept={kind === 'photo' ? 'image/jpeg,image/png,image/webp' : 'video/mp4'}
                aria-label={kind === 'photo' ? 'Photo file' : 'Video file'}
                className="mt-2 block w-full text-sm"
                disabled={busy || verified}
                onChange={(e) => {
                  const file = e.target.files?.[0]
                  if (!file) return
                  if (kind === 'photo') void handlePhotoFile(file)
                  else void handleVideoFile(file)
                }}
              />

              {stage === 'uploading' && (
                <div className="mt-2">
                  <div className="h-2 w-full overflow-hidden rounded-full bg-stone-200">
                    <div
                      className="h-full rounded-full bg-leaf-500 transition-all"
                      style={{ width: `${progress}%` }}
                      data-testid="upload-progress"
                    />
                  </div>
                  <p className="mt-1 text-xs text-stone-600">Uploading… {progress}%</p>
                </div>
              )}
              {stage === 'verifying' && (
                <p className="mt-2 text-xs text-stone-600">Verifying the uploaded {kind}…</p>
              )}
              {verified && (
                <p className="mt-2 rounded bg-leaf-50 p-2 text-xs font-medium text-leaf-800">
                  {verifiedLabel}
                  {current?.size_bytes ? ` (${(current.size_bytes / (1024 * 1024)).toFixed(1)} MB)` : ''}
                </p>
              )}
            </div>
          </>
        )}

        <div className="flex gap-2">
          <Button type="submit" variant="secondary" className="flex-1" disabled={busy}>
            Save draft
          </Button>
          <Button
            type="button"
            className="flex-1"
            disabled={busy || !canPublish}
            onClick={() => void handlePublish()}
          >
            {canPublish ? 'Publish' : `Verify ${mediaLabel.toLowerCase()} first`}
          </Button>
        </div>
      </form>
    </Sheet>
  )
}
