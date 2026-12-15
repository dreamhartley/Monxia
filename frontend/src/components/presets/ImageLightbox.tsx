import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { AnimatePresence, motion } from 'framer-motion'

export interface LightboxOrigin {
  x: number
  y: number
}

export interface LightboxImage {
  url: string
  alt?: string
  origin?: LightboxOrigin
}

interface ImageLightboxProps {
  image: LightboxImage | null
  onClose: () => void
}

export function ImageLightbox({ image, onClose }: ImageLightboxProps) {
  const overlayRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!image) return
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [image, onClose])

  // 大图是独立 Portal：阻止 pointerdown 冒泡到 document，
  // 否则上层 Dialog 会把它当成“点击弹窗外部”而一起关闭。
  useEffect(() => {
    const overlay = overlayRef.current
    if (!image || !overlay) return
    const stopPointerDown = (event: PointerEvent) => event.stopPropagation()
    overlay.addEventListener('pointerdown', stopPointerDown)
    return () => overlay.removeEventListener('pointerdown', stopPointerDown)
  }, [image])

  if (typeof document === 'undefined') return null

  const offsetX = image?.origin ? image.origin.x - window.innerWidth / 2 : 0
  const offsetY = image?.origin ? image.origin.y - window.innerHeight / 2 : 0

  return createPortal(
    <AnimatePresence>
      {image && (
        <div
          ref={overlayRef}
          className="pointer-events-auto fixed inset-0 z-[120] flex items-center justify-center bg-black/80 backdrop-blur-sm"
          onClick={onClose}
          role="presentation"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            className="absolute inset-0"
          />
          <motion.img
            src={image.url}
            alt={image.alt || '参考图'}
            className="z-10 max-h-[90vh] max-w-[90vw] cursor-zoom-out rounded-lg object-contain shadow-2xl"
            initial={{
              opacity: 0,
              scale: 0.1,
              x: offsetX,
              y: offsetY,
            }}
            animate={{ opacity: 1, scale: 1, x: 0, y: 0 }}
            transition={{
              type: 'spring',
              stiffness: 260,
              damping: 25,
            }}
            onClick={(event) => {
              event.stopPropagation()
              onClose()
            }}
          />
        </div>
      )}
    </AnimatePresence>,
    document.body
  )
}
