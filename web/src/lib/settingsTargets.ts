export type OpenSettings = (module: string, tab?: string) => void
export function settingsTarget(key: string | null = '', group = ''): [string, string] {
  key = key ?? ''
  if (key === 'createhub_beatreel_template' || key === 'createhub_beatreel_aspect') return ['models', 'engine']
  if (key.startsWith('model_') || key === 'ai_model' || key === 'pain_model') return ['models', 'info']
  if (key === 'createhub_account_route') return ['publish', 'accounts']
  if (key.startsWith('createhub_upload_') || key.startsWith('publish_') || group === 'publish') return ['publish', 'queue']
  if (group === 'report') return ['video', 'report']
  if (group === 'createhub' || key.startsWith('createhub_')) return ['video', 'auto']
  if (group === 'ai' || group === 'pain' || group === 'translation') return ['process', group]
  if (group === 'collection' || group === 'radar') return ['collect', group]
  if (group === 'articles') return ['publish', 'articles']
  return ['sources', 'feeds']
}
