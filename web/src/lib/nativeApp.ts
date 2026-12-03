/**
 * 和 Android 外壳（android/，WebView）配合。
 *
 * 外壳会在 User-Agent 里带上 InfoHubAndroid；网页据此：
 *  1. 把页面顶边的底色和明暗通过 console 上报，外壳让状态栏区域、系统图标跟着变
 *     （网页默认是浅色主题，手机却开着深色模式时，不再出现浅色页面顶着一条深色条）；
 *  2. 在设置里显示只有 App 才有的入口（infohub-app:// 链接由外壳接住，弹原生对话框）。
 * 浏览器里这些都是空操作。
 */
export const isAndroidApp = (): boolean => /InfoHubAndroid/.test(navigator.userAgent)

/** App 版本号（来自 User-Agent 里的 InfoHubAndroid/x.y.z）；不在 App 里返回 null。 */
export const appVersion = (): string | null => navigator.userAgent.match(/InfoHubAndroid\/([0-9A-Za-z.]+)/)?.[1] ?? null

export const APP_LINKS = {
  serverSettings: 'infohub-app://server-settings',
  clearLogin: 'infohub-app://clear-login',
  checkUpdate: 'infohub-app://check-update',
} as const

const hex = (n: number) => n.toString(16).padStart(2, '0')

/** 屏幕最上沿那个像素实际显示的底色：沿着元素往上找第一个不透明的背景。 */
function topEdgeColor(): string {
  let el: Element | null = document.elementFromPoint(Math.floor(window.innerWidth / 2), 2)
  while (el) {
    const m = getComputedStyle(el).backgroundColor.match(/rgba?\(([^)]+)\)/)
    if (m) {
      const [r, g, b, a = '1'] = m[1].split(/[ ,/]+/).filter(Boolean)
      if (Number(a) > 0.95) return `#${hex(+r)}${hex(+g)}${hex(+b)}`
    }
    el = el.parentElement
  }
  return '#ffffff'
}

function isDark(): boolean {
  const theme = document.documentElement.getAttribute('data-theme')
  return theme ? theme === 'dark' : window.matchMedia('(prefers-color-scheme: dark)').matches
}

/** 只在变化时上报；切页面（列表 ↔ 阅读页底色不同）、切主题都会被轮询接住。 */
export function startNativeChromeSync(): void {
  if (!isAndroidApp()) return
  let last = ''
  const report = () => {
    const payload = `${topEdgeColor()}|${isDark() ? 'dark' : 'light'}`
    if (payload === last) return
    last = payload
    console.info(`infohub-chrome:${payload}`)
  }
  report()
  window.setInterval(report, 700)
  document.addEventListener('visibilitychange', () => { last = ''; report() })
}
