import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { AnimatePresence, motion } from 'framer-motion'
import { Copy, Pencil, X } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { presetImageUrl, type Preset } from '@/lib/api'
import { useToast } from '@/contexts/ToastContext'
import { PresetImageGallery, type GalleryImage } from './PresetImageGallery'
import { ImageLightbox } from './ImageLightbox'
import type { CardOrigin } from './PresetCard'

interface PresetDetailDialogProps {
  preset: Preset | null
  origin?: CardOrigin | null
  onClose: () => void
  onEdit: (preset: Preset) => void
}

export function PresetDetailDialog({ preset, origin, onClose, onEdit }: PresetDetailDialogProps) {
  const { showToast } = useToast()
  const [previewImage, setPreviewImage] = useState<GalleryImage | null>(null)

  // 弹窗打开时监听 Esc 键（优先关闭大图预览）并锁定页面滚动
  useEffect(() => {
    if (!preset) return

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (previewImage) {
        setPreviewImage(null)
      } else {
        onClose()
      }
    }

    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    window.addEventListener('keydown', handleKeyDown)

    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [preset, previewImage, onClose])

  if (typeof document === 'undefined') return null

  const images: GalleryImage[] = preset
    ? preset.images.map((image) => ({
        key: `image-${image.id}`,
        url: presetImageUrl(image.filename),
        name: `参考图 ${image.id}`,
      }))
    : []

  const copyContent = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      showToast('已复制到剪贴板', 'success')
    } catch {
      showToast('复制失败，请手动选择复制', 'error')
    }
  }

  const closeDetail = () => {
    setPreviewImage(null)
    onClose()
  }

  // 计算点击卡片中心相对视口中心的偏移，使弹窗从卡片方向展开/收回
  const offsetX = origin ? origin.x - window.innerWidth / 2 : 0
  const offsetY = origin ? origin.y - window.innerHeight / 2 : 0

  return (
    <>
      {createPortal(
        <AnimatePresence>
          {preset && (
            <div
              className="fixed inset-0 z-50 flex items-center justify-center p-4"
              role="dialog"
              aria-modal="true"
              aria-label={preset.name}
            >
              {/* 半透明背景遮罩 */}
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.2 }}
                className="fixed inset-0 bg-black/80 backdrop-blur-[2px]"
                onClick={() => {
                  if (!previewImage) closeDetail()
                }}
              />

              {/* 从卡片方向展开的详情窗口 */}
              <motion.div
                key={preset.id}
                initial={{
                  opacity: 0,
                  scale: 0.35,
                  x: offsetX,
                  y: offsetY,
                }}
                animate={{
                  opacity: 1,
                  scale: 1,
                  x: 0,
                  y: 0,
                }}
                exit={{
                  opacity: 0,
                  scale: 0.35,
                  x: offsetX,
                  y: offsetY,
                }}
                transition={{
                  type: 'spring',
                  stiffness: 360,
                  damping: 30,
                  mass: 0.85,
                }}
                className="relative z-10 flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border bg-background shadow-2xl"
              >
                {/* 右上角关闭按钮 */}
                <button
                  type="button"
                  onClick={closeDetail}
                  aria-label="关闭"
                  className="absolute right-4 top-4 rounded-sm opacity-70 ring-offset-background transition-opacity hover:opacity-100 focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2"
                >
                  <X className="h-4 w-4" />
                </button>

                {/* 标题栏 */}
                <div className="flex flex-col space-y-1.5 border-b px-6 py-4 text-left">
                  <h2 className="flex items-center gap-2 pr-6 text-lg font-semibold leading-none tracking-tight">
                    <span className="truncate">{preset.name}</span>
                    <Badge
                      variant={preset.format === 'noob' ? 'secondary' : 'default'}
                      className="shrink-0"
                    >
                      {preset.format === 'noob' ? 'NOOB' : 'NAI'}
                    </Badge>
                  </h2>
                </div>

                {/* 内容区域 */}
                <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-4">
                  {preset.description && (
                    <p className="text-sm text-muted-foreground">{preset.description}</p>
                  )}

                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-medium">画师串内容</span>
                      <span className="text-xs text-muted-foreground">点击内容即可复制</span>
                    </div>
                    <div
                      role="button"
                      tabIndex={0}
                      onClick={() => void copyContent(preset.text)}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault()
                          void copyContent(preset.text)
                        }
                      }}
                      className="group relative max-h-48 cursor-pointer overflow-y-auto rounded-md border bg-muted/40 p-3 pr-10 font-mono text-sm transition-colors hover:border-primary/40 hover:bg-muted/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/50"
                      title="点击复制"
                    >
                      <span className="whitespace-pre-wrap break-all">
                        {preset.text || '（空画师串）'}
                      </span>
                      <Copy className="absolute right-3 top-3 h-4 w-4 text-muted-foreground opacity-70 group-hover:opacity-100" />
                    </div>
                  </div>

                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-medium">参考样图</span>
                      <span className="text-xs text-muted-foreground">{images.length}/5</span>
                    </div>
                    <PresetImageGallery
                      images={images}
                      max={5}
                      readOnly
                      onPreview={(image) => setPreviewImage(image)}
                    />
                  </div>
                </div>

                {/* 底部操作栏 */}
                <div className="flex flex-row items-center justify-between gap-2 border-t px-6 py-3">
                  <span className="hidden text-xs text-muted-foreground sm:inline">
                    参考图仅保存在本机，不参与导出
                  </span>
                  <div className="ml-auto flex items-center gap-2">
                    <Button type="button" onClick={() => onEdit(preset)}>
                      <Pencil className="mr-1.5 h-4 w-4" />
                      编辑
                    </Button>
                  </div>
                </div>
              </motion.div>
            </div>
          )}
        </AnimatePresence>,
        document.body
      )}

      {previewImage && (
        <ImageLightbox
          url={previewImage.url}
          alt={previewImage.name}
          onClose={() => setPreviewImage(null)}
        />
      )}
    </>
  )
}
