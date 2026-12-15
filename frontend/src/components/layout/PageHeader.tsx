import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/** 列表页统一的内容最大宽度：标题栏、工具栏、卡片区共用，宽屏下三者左右对齐 */
export const PAGE_CONTAINER = 'mx-auto w-full max-w-[96rem]'

interface PageHeaderProps {
  title: string
  description?: string
  /** 右上角操作区（如添加按钮） */
  action?: ReactNode
}

/** 列表页顶部标题栏：标题 + 描述 + 右侧操作，三个管理页保持一致的位置与尺寸 */
export function PageHeader({ title, description, action }: PageHeaderProps) {
  return (
    <header className="flex h-14 shrink-0 items-center border-b border-border/50 bg-card/30 px-4 backdrop-blur-sm md:h-16 md:px-6">
      <div className={cn(PAGE_CONTAINER, 'flex items-center justify-between gap-3')}>
        <div className="min-w-0">
          <h1 className="truncate text-lg font-semibold text-foreground md:text-xl">{title}</h1>
          {description && (
            <p className="hidden truncate text-sm text-muted-foreground sm:block">{description}</p>
          )}
        </div>
        {action && <div className="flex shrink-0 items-center gap-2">{action}</div>}
      </div>
    </header>
  )
}
