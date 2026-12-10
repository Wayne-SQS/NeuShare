/**
 * AI 助手快捷指令定义。
 *
 * type=local    纯前端动作，不发请求（/新对话、/思考 …）
 * type=semantic 需要参数或后端配合：
 *   command=web/platform/compact 直接透传给后端 ChatRequest.command
 *   command=resource 由前端把 /资料 <ID> 解析成会话上下文
 */
export const AI_COMMANDS = [
  { name: '/帮助', desc: '查看所有可用指令', type: 'local', action: 'help' },
  { name: '/新对话', desc: '开启新会话，上下文清零', type: 'local', action: 'new' },
  { name: '/清空', desc: '清空输入框', type: 'local', action: 'clear' },
  { name: '/思考', desc: '切换深度思考模式', type: 'local', action: 'thinking' },
  { name: '/全屏', desc: '打开专注模式页面', type: 'local', action: 'fullscreen' },
  {
    name: '/联网',
    desc: '强制联网检索后回答，例：/联网 2027 考研大纲',
    type: 'semantic',
    command: 'web'
  },
  {
    name: '/站内',
    desc: '只用平台资料回答，例：/站内 进程调度',
    type: 'semantic',
    command: 'platform'
  },
  {
    name: '/资料',
    desc: '把资料设为上下文，例：/资料 42 讲讲重点',
    type: 'semantic',
    command: 'resource'
  },
  {
    name: '/出题',
    desc: '按站内笔记出一套自测题，例：/出题 进程调度',
    type: 'semantic',
    command: 'quiz'
  },
  {
    name: '/计划',
    desc: '生成带复习点的学习计划，例：/计划 考研 408 14 天',
    type: 'semantic',
    command: 'plan'
  },
  {
    name: '/梳理',
    desc: '把站内资料整理成知识大纲，例：/梳理 线性代数',
    type: 'semantic',
    command: 'outline'
  },
  {
    name: '/讲解',
    desc: '费曼式分层讲解，例：/讲解 死锁',
    type: 'semantic',
    command: 'explain'
  },
  {
    name: '/压缩',
    desc: '归纳压缩当前会话上下文',
    type: 'semantic',
    command: 'compact'
  }
]

/** 输入以 / 开头且未输入空格时，给出匹配的指令列表。 */
export function filterCommands(text) {
  const t = String(text || '')
  if (!t.startsWith('/') || /\s/.test(t)) return []
  return AI_COMMANDS.filter((c) => c.name.startsWith(t))
}

/**
 * 解析一条完整指令，如「/联网 2027 大纲」→ { cmd, arg: '2027 大纲' }。
 * 不是合法指令时返回 null。
 */
export function parseCommand(text) {
  const m = String(text || '').trim().match(/^\/(\S+)(?:\s+([\s\S]*))?$/)
  if (!m) return null
  const name = '/' + m[1]
  const cmd = AI_COMMANDS.find((c) => c.name === name)
  return cmd ? { cmd, arg: (m[2] || '').trim() } : null
}
