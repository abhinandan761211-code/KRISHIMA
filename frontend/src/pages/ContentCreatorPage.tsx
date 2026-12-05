import { useQuery } from '../lib/useQuery'
import { api } from '../api/client'
import { Card, SectionTitle } from '../components/ui'
import { MyPostsPage } from './LearnPages'
import { formatDateTime } from '../lib/format'

/**
 * Content Creator dashboard.
 *
 * Uses the **same** My Posts editor as every other account (one editor, one code
 * path). This wrapper adds creator-oriented context: how many posts are published,
 * and which videos are still waiting for verification.
 */
export function ContentCreatorPage() {
  const mine = useQuery(() => api.myPosts(), [])
  const all = mine.data?.items ?? []
  const published = all.filter((p) => p.status === 'published').length
  const drafts = all.filter((p) => p.status === 'draft').length
  const videosAwaiting = all.filter(
    (p) => p.kind === 'video' && p.upload_status !== 'ready' && p.status === 'draft',
  )
  const photosAwaiting = all.filter(
    (p) => p.kind === 'photo' && p.upload_status !== 'ready' && p.status === 'draft',
  )
  const mediaAwaiting = videosAwaiting.length + photosAwaiting.length
  const latest = all.find((p) => p.published_at)

  return (
    <div>
      <SectionTitle>Creator studio</SectionTitle>

      <div className="mb-4 grid grid-cols-3 gap-2">
        <Stat label="Published" value={published} tone="leaf" />
        <Stat label="Drafts" value={drafts} tone="amber" />
        <Stat label="Media pending" value={mediaAwaiting} tone="stone" />
      </div>

      {latest && (
        <Card className="mb-4">
          <p className="text-[11px] uppercase tracking-wide text-stone-400">Latest published</p>
          <p className="mt-0.5 text-sm font-semibold text-stone-900">{latest.title}</p>
          <p className="text-xs text-stone-500">{formatDateTime(latest.published_at)}</p>
        </Card>
      )}

      {mediaAwaiting > 0 && (
        <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          <p className="font-semibold">
            {mediaAwaiting} post{mediaAwaiting === 1 ? '' : 's'} still need an upload
          </p>
          <p className="mt-1 text-xs">
            Open the draft below and upload its image or MP4. A video or photo post cannot be
            published until the upload is verified.
          </p>
        </div>
      )}

      <MyPostsPage onCountChange={mine.reload} />
    </div>
  )
}

function Stat({ label, value, tone }: { label: string; value: number; tone: 'leaf' | 'amber' | 'stone' }) {
  const tones = {
    leaf: 'bg-leaf-50 text-leaf-800',
    amber: 'bg-amber-50 text-amber-800',
    stone: 'bg-stone-100 text-stone-700',
  } as const
  return (
    <div className={`rounded-xl p-3 text-center ${tones[tone]}`}>
      <p className="text-xl font-extrabold">{value}</p>
      <p className="text-[11px] font-medium">{label}</p>
    </div>
  )
}
