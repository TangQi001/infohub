import { notifySubscriptionsChanged, openAddSubscription, PresetCards } from './AddSubscription'
import Icon from './Icon'
import { t } from '../lib/i18n'

/**
 * 0 订阅时阅读器主区域的起步页（2026-12-05）：订阅包一键订上，或者打开「添加订阅」对话框的某一页。
 * compact：文章列表那一栏很窄，只放三个入口按钮。
 */
export default function Onboarding({ compact = false }: { compact?: boolean }) {
  const actions = (
    <div className={compact ? 'onboarding-actions is-compact' : 'onboarding-actions'}>
      <button onClick={() => openAddSubscription('add')}>
        <Icon name="rss" size={18} /><span><b>{t('onboarding.pasteTitle')}</b><small>{t('onboarding.pasteDesc')}</small></span>
      </button>
      <button onClick={() => openAddSubscription('discover')}>
        <Icon name="compass" size={18} /><span><b>{t('onboarding.browseTitle')}</b><small>{t('onboarding.browseDesc')}</small></span>
      </button>
      <button onClick={() => openAddSubscription('import')}>
        <Icon name="file" size={18} /><span><b>{t('onboarding.importTitle')}</b><small>{t('onboarding.importDesc')}</small></span>
      </button>
    </div>
  )
  if (compact) {
    return (
      <div className="onboarding is-compact">
        <p className="onboarding-compact-title">{t('onboarding.compactTitle')}</p>
        <p className="onboarding-sub">{t('onboarding.compactSub')}</p>
        {actions}
      </div>
    )
  }
  return (
    <div className="onboarding">
      <div className="onboarding-inner">
        <p className="eyebrow">{t('onboarding.eyebrow')}</p>
        <h1 className="onboarding-title">{t('onboarding.title')}</h1>
        <p className="onboarding-sub">{t('onboarding.sub')}</p>
        {actions}
        <h2 className="onboarding-section">{t('onboarding.presets')}</h2>
        <PresetCards onChanged={notifySubscriptionsChanged} />
      </div>
    </div>
  )
}
