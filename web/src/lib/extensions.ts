// 插件的前端组件登记处（PublishHub、出片引擎、工具选题……）。用 import.meta.glob 取：删掉某个插件的文件也能照常构建，
// 文件不在就是 undefined，入口自动隐藏。插件开没开、有没有权限看 lib/plugins.ts（后端 app/plugins）。
// 别处不要直接 import 这些文件，统一从这里拿。
import type { ComponentType } from 'react'

type Mod = Record<string, unknown>
// eager：和原来的静态 import 一样打进主包，不多一次请求。路径必须是字面量。
const files = import.meta.glob<Mod>(
  [
    '../components/PublishHub.tsx',
    '../components/BeatreelModels.tsx',
    '../components/EngineSettings.tsx',
    '../components/ToolTopicBoard.tsx',
    '../components/ChangeReviewBoard.tsx',
    './publishhubApi.ts',
  ],
  { eager: true },
)

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyComponent = ComponentType<any>
const component = (path: string) => files[path]?.default as AnyComponent | undefined

/** 外部 PublishHub 发布中台（工作区 publishhub）。 */
export const PublishHub = component('../components/PublishHub.tsx')
/** beatreel 出片引擎的模型设置页。 */
export const BeatreelModels = component('../components/BeatreelModels.tsx')
/** 出片引擎的默认模板 / 画面方向。 */
export const EngineSettings = component('../components/EngineSettings.tsx')
/** 热点工具选题看板（阅读器里 ToolScout 推来的条目）。 */
export const ToolTopicBoard = component('../components/ToolTopicBoard.tsx')
/** 修改验收看板（阅读器里 AutoFix 推来的修改报告）。 */
export const ChangeReviewBoard = component('../components/ChangeReviewBoard.tsx')

const publishhub = files['./publishhubApi.ts']
export const hasPublishHub = Boolean(PublishHub && publishhub)
export const PUBLISH_PAGES = (publishhub?.PUBLISH_PAGES ?? []) as readonly { id: string; label: string; icon: string }[]
export const publishPage = (publishhub?.publishPage ?? (() => 'overview')) as (raw: string | null | undefined) => string
