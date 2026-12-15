import { ChevronRight } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import type { Preset } from '@/lib/api'

export interface CardOrigin {
  x: number
  y: number
}

interface PresetCardProps {
  preset: Preset
  onOpen: (preset: Preset, origin: CardOrigin) => void
}

/**
 * 轻量画师串卡片：只展示「格式标签 + 名称」。
 * 备注等内容进入详情查看，保证每张卡片高度一致、网格排列整齐。
 */
export function PresetCard({ preset, onOpen }: PresetCardProps) {
  const isNoob = preset.format === 'noob'

  const triggerOpen = (element: HTMLElement) => {
    const rect = element.getBoundingClientRect()
    onOpen(preset, {
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2,
    })
  }

  return (
    <Card
      role="button"
      tabIndex={0}
      onClick={(event) => triggerOpen(event.currentTarget)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          triggerOpen(event.currentTarget)
        }
      }}
      className="group flex cursor-pointer items-center gap-3 rounded-xl border-border/50 bg-card/80 px-4 py-3.5 backdrop-blur-sm transition-all duration-300 hover:border-primary/30 hover:bg-card hover:shadow-lg hover:shadow-primary/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/50"
    >
      <Badge
        variant="outline"
        className={cn(
          'w-11 shrink-0 justify-center border-transparent px-0 py-1 text-[11px] font-semibold',
          isNoob
            ? 'bg-secondary text-secondary-foreground'
            : 'bg-primary/10 text-primary'
        )}
      >
        {isNoob ? 'NOOB' : 'NAI'}
      </Badge>
      <span className="min-w-0 flex-1 truncate text-[15px] font-medium leading-6 text-foreground">
        {preset.name}
      </span>
      <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground opacity-0 transition-opacity duration-300 group-hover:opacity-70 group-focus-visible:opacity-70" />
    </Card>
  )
}
