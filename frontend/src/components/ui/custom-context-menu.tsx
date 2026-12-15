import { useEffect, useLayoutEffect, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { AnimatePresence, motion } from 'framer-motion'
import { cn } from '@/lib/utils'

export interface ContextMenuPosition {
  x: number
  y: number
}

interface CustomContextMenuProps {
  position: ContextMenuPosition | null
  onClose: () => void
  children: ReactNode
  className?: string
}

const VIEWPORT_PADDING = 8

/**
 * 自定义右键菜单：通过 Portal 挂载到 body，自动避免溢出视口，
 * 样式与 DropdownMenu 保持一致。
 */
export function CustomContextMenu({
  position,
  onClose,
  children,
  className,
}: CustomContextMenuProps) {
  const menuRef = useRef<HTMLDivElement>(null)

  // 根据实际菜单尺寸做视口边界修正，在浏览器绘制前同步更新位置
  useLayoutEffect(() => {
    const menu = menuRef.current
    if (!position || !menu) return

    const rect = menu.getBoundingClientRect()
    const vw = window.innerWidth
    const vh = window.innerHeight

    let left = position.x
    let top = position.y
    let originX = 'left'
    let originY = 'top'

    if (left + rect.width + VIEWPORT_PADDING > vw) {
      left = Math.max(VIEWPORT_PADDING, position.x - rect.width)
      originX = 'right'
    }
    if (top + rect.height + VIEWPORT_PADDING > vh) {
      top = Math.max(VIEWPORT_PADDING, position.y - rect.height)
      originY = 'bottom'
    }

    menu.style.left = `${left}px`
    menu.style.top = `${top}px`
    menu.style.transformOrigin = `${originY} ${originX}`
  }, [position])

  // 点击外部、按 Esc、滚动或窗口尺寸变化时自动关闭
  useEffect(() => {
    if (!position) return

    const handlePointerDown = (event: PointerEvent) => {
      if (menuRef.current?.contains(event.target as Node)) return
      onClose()
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
      }
    }

    const handleDismiss = () => onClose()

    document.addEventListener('pointerdown', handlePointerDown, true)
    document.addEventListener('keydown', handleKeyDown)
    window.addEventListener('resize', handleDismiss)
    window.addEventListener('scroll', handleDismiss, true)

    return () => {
      document.removeEventListener('pointerdown', handlePointerDown, true)
      document.removeEventListener('keydown', handleKeyDown)
      window.removeEventListener('resize', handleDismiss)
      window.removeEventListener('scroll', handleDismiss, true)
    }
  }, [position, onClose])

  if (typeof document === 'undefined') return null

  return createPortal(
    <AnimatePresence>
      {position && (
        <motion.div
          key={`${position.x}-${position.y}`}
          ref={menuRef}
          role="menu"
          initial={{ opacity: 0, scale: 0.95 }}
          animate={{ opacity: 1, scale: 1 }}
          exit={{ opacity: 0, scale: 0.95 }}
          transition={{ duration: 0.12, ease: [0.22, 1, 0.36, 1] }}
          style={{
            left: position.x,
            top: position.y,
            transformOrigin: 'top left',
          }}
          onContextMenu={(event) => event.preventDefault()}
          className={cn(
            'fixed z-50 min-w-[9rem] overflow-hidden rounded-md border border-border/60 bg-popover/95 p-1 text-popover-foreground shadow-lg backdrop-blur-md',
            className
          )}
        >
          {children}
        </motion.div>
      )}
    </AnimatePresence>,
    document.body
  )
}

interface ContextMenuItemProps {
  onClick: () => void
  children: ReactNode
  destructive?: boolean
  className?: string
}

export function ContextMenuItem({
  onClick,
  children,
  destructive = false,
  className,
}: ContextMenuItemProps) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      className={cn(
        'relative flex w-full cursor-pointer select-none items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm outline-none transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:bg-accent focus-visible:text-accent-foreground [&>svg]:size-4 [&>svg]:shrink-0',
        destructive &&
          'text-destructive hover:bg-destructive/10 hover:text-destructive focus-visible:bg-destructive/10 focus-visible:text-destructive',
        className
      )}
    >
      {children}
    </button>
  )
}

export function ContextMenuSeparator({ className }: { className?: string }) {
  return <div role="separator" className={cn('-mx-1 my-1 h-px bg-muted', className)} />
}
