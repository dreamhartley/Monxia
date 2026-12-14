import { useEffect, useMemo, useState } from 'react'
import { AlertCircle, Loader2, Plus, Search, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import { cn } from '@/lib/utils'
import { presetApi, type Preset, type PresetFormat } from '@/lib/api'
import { hasDraftContent, usePresetDraft } from '@/lib/presetDraft'
import { usePresetEditor } from '@/contexts/PresetEditorContext'
import { useToast } from '@/contexts/ToastContext'
import { PresetCard } from '@/components/presets/PresetCard'
import { PresetDetailDialog } from '@/components/presets/PresetDetailDialog'

/** 格式筛选：全部 / 仅 NAI / 仅 NOOB */
type FormatFilter = 'all' | PresetFormat

const FORMAT_FILTERS: { value: FormatFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'nai', label: 'NAI' },
  { value: 'noob', label: 'NOOB' },
]

export default function PresetsPage() {
  const [presets, setPresets] = useState<Preset[]>([])
  const [loading, setLoading] = useState(true)
  const [detailPreset, setDetailPreset] = useState<Preset | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const [formatFilter, setFormatFilter] = useState<FormatFilter>('all')
  const draft = usePresetDraft()
  const { openDraft, openEdit, revision } = usePresetEditor()
  const { showToast } = useToast()

  useEffect(() => {
    let cancelled = false

    const load = async () => {
      try {
        const res = await presetApi.getAll()
        if (cancelled) return
        if (res.success && res.data) {
          setPresets(res.data)
        } else {
          showToast(res.error || '加载画师串失败', 'error')
        }
      } catch {
        if (!cancelled) showToast('加载画师串失败', 'error')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    void load()
    return () => {
      cancelled = true
    }
  }, [revision, showToast])

  // 关键词同时匹配名称与备注，格式筛选叠加生效
  const filteredPresets = useMemo(() => {
    const keyword = searchQuery.trim().toLowerCase()
    return presets.filter((preset) => {
      if (formatFilter !== 'all' && preset.format !== formatFilter) return false
      if (!keyword) return true
      return (
        preset.name.toLowerCase().includes(keyword) ||
        (preset.description ?? '').toLowerCase().includes(keyword)
      )
    })
  }, [presets, searchQuery, formatFilter])

  const resetFilters = () => {
    setSearchQuery('')
    setFormatFilter('all')
  }

  const hasDraft = hasDraftContent(draft)
  const editDraft = hasDraft && draft?.mode === 'edit'

  return (
    <div className="flex h-full flex-1 flex-col">
      <header className="flex h-14 shrink-0 items-center border-b border-border/50 bg-card/30 px-4 backdrop-blur-sm md:h-16 md:px-6">
        {/* 与下方卡片区共用同一容器宽度，宽屏下标题与卡片始终对齐 */}
        <div className="mx-auto flex w-full max-w-[96rem] items-center justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold text-foreground md:text-xl">画师串</h1>
            <p className="hidden text-sm text-muted-foreground sm:block">
              管理常用的画师组合预设
            </p>
          </div>
          <Button onClick={openDraft} className="shrink-0 gap-2">
            <Plus className="h-4 w-4" />
            <span className="hidden sm:inline">
              {hasDraft ? (editDraft ? '继续编辑' : '继续编辑草稿') : '创建画师串'}
            </span>
            <span className="sm:hidden">{hasDraft ? '草稿' : '创建'}</span>
            {hasDraft && (
              <span className="ml-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-primary-foreground/20 px-1 text-[10px] font-semibold">
                {draft?.tags.length ?? 0}
              </span>
            )}
          </Button>
        </div>
      </header>

      <ScrollArea className="flex-1">
        {/* 工具栏：滚动时吸顶，搜索名称/备注 + 格式筛选 */}
        {!loading && presets.length > 0 && (
          <div className="sticky top-0 z-10 border-b border-border/30 bg-background/60 backdrop-blur-md">
            <div className="px-4 py-3 md:px-6">
              <div className="mx-auto flex w-full max-w-[96rem] flex-col gap-2 sm:flex-row sm:items-center sm:gap-3">
                <div className="relative w-full sm:max-w-xs">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    value={searchQuery}
                    onChange={(event) => setSearchQuery(event.target.value)}
                    placeholder="搜索名称或备注…"
                    aria-label="搜索画师串"
                    className="border-border/50 bg-card/50 pl-9 pr-8"
                  />
                  {searchQuery && (
                    <button
                      type="button"
                      onClick={() => setSearchQuery('')}
                      aria-label="清空搜索"
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground transition-colors hover:text-foreground"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  )}
                </div>

                <div className="flex items-center justify-between gap-3 sm:ml-auto sm:justify-end">
                  <div className="flex items-center gap-1 rounded-lg border border-border/50 bg-card/50 p-1">
                    {FORMAT_FILTERS.map((item) => (
                      <button
                        key={item.value}
                        type="button"
                        onClick={() => setFormatFilter(item.value)}
                        aria-pressed={formatFilter === item.value}
                        className={cn(
                          'h-7 rounded-md px-3 text-xs font-medium transition-colors',
                          formatFilter === item.value
                            ? 'bg-primary/10 text-primary'
                            : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
                        )}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                  <span className="whitespace-nowrap text-xs text-muted-foreground">
                    共 {filteredPresets.length} 个
                  </span>
                </div>
              </div>
            </div>
          </div>
        )}

        <div className="px-4 py-4 md:px-6 md:py-6">
          <div className="mx-auto max-w-[96rem]">
            {loading ? (
              <div className="flex h-64 items-center justify-center">
                <Loader2 className="h-8 w-8 animate-spin text-primary" />
              </div>
            ) : presets.length === 0 ? (
              <div className="flex h-64 flex-col items-center justify-center text-muted-foreground">
                <AlertCircle className="mb-4 h-12 w-12" />
                <p className="text-lg font-medium">暂无画师串</p>
                <p className="text-sm">创建画师串来快速复用常用的画师组合</p>
              </div>
            ) : filteredPresets.length === 0 ? (
              <div className="flex h-64 flex-col items-center justify-center text-muted-foreground">
                <Search className="mb-4 h-12 w-12" />
                <p className="text-lg font-medium">未找到匹配的画师串</p>
                <p className="text-sm">试试其他关键词，或切换格式筛选</p>
                <Button variant="outline" size="sm" className="mt-4" onClick={resetFilters}>
                  清空筛选
                </Button>
              </div>
            ) : (
              /* auto-fill：卡片数由窗口宽度决定，卡片宽度保持一致、整体居中 */
              <div className="grid grid-cols-[repeat(auto-fill,minmax(17rem,1fr))] gap-3 pb-24 md:gap-4">
                {filteredPresets.map((preset) => (
                  <PresetCard key={preset.id} preset={preset} onOpen={setDetailPreset} />
                ))}
              </div>
            )}
          </div>
        </div>
      </ScrollArea>

      {detailPreset && (
        <PresetDetailDialog
          preset={detailPreset}
          onClose={() => setDetailPreset(null)}
          onEdit={(preset) => {
            setDetailPreset(null)
            openEdit(preset)
          }}
        />
      )}
    </div>
  )
}
