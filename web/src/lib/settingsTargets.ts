export type OpenSettings = (module: string, tab?: string) => void
export function settingsTarget(key: string | null = '', group = ''): [string, string] {
  key = key ?? ''
  if (key === 'createhub_beatreel_template' || key === 'createhub_beatreel_aspect') return ['models', 'engine']
  if (key === 'model_createhub_storyboard') return ['creative', 'storyboard']
  if (key.startsWith('model_')) return ['creative', 'info']
  if (key === 'ai_model') return ['process', 'ai']
  if (key === 'pain_model') return ['process', 'pain']
  if (key === 'createhub_account_route') return ['publish', 'accounts']
  if (key.startsWith('createhub_upload_') || key.startsWith('publish_') || group === 'publish') return ['publish', 'queue']
  if (group === 'report') return ['creative', 'report']
  if (group === 'createhub' || key.startsWith('createhub_')) return ['models', 'auto']
  if (group === 'ai' || group === 'pain' || group === 'translation') return ['process', group]
  if (group === 'collection' || group === 'radar') return ['collect', group]
  if (key.startsWith('x_search_') || key.startsWith('twitter_')) return ['social', 'settings']
  if (group === 'articles') return ['publish', 'articles']
  return ['sources', 'feeds']
}
