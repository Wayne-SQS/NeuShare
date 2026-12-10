<template>
  <div class="ai-page">
    <!-- 左侧：会话列表 -->
    <aside class="ai-sidebar" :class="{ 'is-open': sidebarOpen }">
      <div class="sidebar-head">
        <div class="brand">
          <el-icon class="brand-icon"><ChatDotRound /></el-icon>
          <span>AI 学习助手</span>
        </div>
        <button class="new-chat-btn" type="button" @click="handleNewChat">
          <el-icon><Plus /></el-icon>
          <span>新建对话</span>
        </button>
      </div>

      <div class="conv-list">
        <div v-if="loadingConv" class="conv-empty">加载中…</div>
        <template v-else-if="conversations.length">
          <div
            v-for="c in conversations"
            :key="c.id"
            class="conv-item"
            :class="{ active: c.id === currentId }"
            @click="selectConversation(c.id)"
          >
            <div class="conv-main">
              <span class="conv-title" :title="c.title">{{ c.title }}</span>
              <span class="conv-time">{{ formatTime(c.updated_at) }}</span>
            </div>
            <button
              class="conv-del"
              type="button"
              title="删除会话"
              @click.stop="handleDelete(c.id)"
            >
              <el-icon><Delete /></el-icon>
            </button>
          </div>
        </template>
        <div v-else class="conv-empty">还没有对话，开始提问吧</div>
      </div>
    </aside>

    <!-- 移动端遮罩 -->
    <div v-if="sidebarOpen" class="sidebar-mask" @click="sidebarOpen = false"></div>

    <!-- 右侧：消息区 + 输入框 -->
    <section class="ai-main">
      <div class="ai-main-head">
        <button class="menu-btn" type="button" @click="sidebarOpen = !sidebarOpen">
          <el-icon><ChatLineRound /></el-icon>
        </button>
        <div class="ai-main-title">
          <span>AI 学习助手</span>
          <small>基于 NeuShare 知识库检索作答</small>
        </div>
      </div>

      <div v-if="contextResourceId" class="context-chip">
        <el-icon><Document /></el-icon>
        <span>正在咨询资料：{{ contextResourceTitle || `#${contextResourceId}` }}</span>
        <button class="chip-close" type="button" @click="clearContext" title="清除上下文">
          <el-icon><Close /></el-icon>
        </button>
      </div>

      <div class="messages" ref="messagesEl">
        <!-- 空态欢迎 -->
        <div v-if="!messages.length" class="welcome">
          <div class="welcome-hero">
            <div class="welcome-avatar"><el-icon :size="28"><ChatDotRound /></el-icon></div>
            <h2>你好，我是 NeuShare AI 助手</h2>
            <p>我可以检索平台的学习笔记与资料库，围绕你的问题给出引用来源的回答，并推荐相关资料。</p>
          </div>
          <div class="example-grid">
            <button
              v-for="q in exampleQuestions"
              :key="q"
              class="example-card"
              type="button"
              @click="send(q)"
            >
              <el-icon class="example-icon"><Search /></el-icon>
              <span>{{ q }}</span>
            </button>
          </div>
        </div>

        <!-- 消息流 -->
        <div
          v-for="(m, idx) in messages"
          :key="idx"
          class="msg"
          :class="m.role === 'user' ? 'msg-user' : 'msg-ai'"
        >
          <div class="msg-avatar" :class="m.role === 'user' ? 'avatar-user' : 'avatar-ai'">
            <el-icon v-if="m.role === 'user'"><User /></el-icon>
            <el-icon v-else><ChatDotRound /></el-icon>
          </div>
          <div class="msg-body">
            <div class="msg-name">{{ m.role === 'user' ? '我' : 'AI 助手' }}</div>
            <div class="bubble" :class="{ 'bubble-error': m.error }">
              <div class="msg-content" v-html="renderContent(m.content)"></div>
              <div v-if="streaming && idx === messages.length - 1 && !m.content" class="cursor">▋</div>
              <div v-if="m.error" class="msg-error">⚠ {{ m.error }}</div>

              <!-- 引用来源 -->
              <div v-if="m.sources && m.sources.length" class="attach-block">
                <div class="attach-title">
                  <el-icon><Document /></el-icon> 引用来源
                </div>
                <div class="source-list">
                  <div
                    v-for="(s, i) in m.sources"
                    :key="i"
                    class="source-item"
                    :class="{ clickable: s.resource_id }"
                    @click="s.resource_id && goResource(s.resource_id)"
                  >
                    <div class="source-head">
                      <el-icon class="source-icon"><Document /></el-icon>
                      <span class="source-ref">{{ s.ref || i + 1 }}</span>
                      <span class="source-title">{{ s.title || s.file_name || '学习笔记' }}</span>
                      <el-icon v-if="s.resource_id" class="source-arrow"><ArrowRight /></el-icon>
                    </div>
                    <div v-if="s.snippet" class="source-snippet">{{ s.snippet }}</div>
                  </div>
                </div>
              </div>

              <!-- 辅助学习卡片：与悬浮窗共用同一套 SSE 契约 -->
              <div v-if="m.quiz" class="attach-block study-block">
                <div class="attach-title"><el-icon><EditPen /></el-icon> 自测题 · 先想再看答案</div>
                <div v-if="!m.quiz.items || !m.quiz.items.length" class="study-empty">
                  {{ m.quiz.notice || '站内暂无可用资料' }}
                </div>
                <div v-for="item in m.quiz.items" :key="item.id" class="quiz-item">
                  <div class="quiz-q"><span class="quiz-no">{{ item.id }}</span>{{ item.question }}</div>
                  <button
                    v-if="!isRevealed(idx, item.id)"
                    class="quiz-btn"
                    type="button"
                    @click="reveal(idx, item.id)"
                  >查看答案</button>
                  <div v-else class="quiz-answer">
                    <div class="quiz-a"><strong>答案</strong> {{ item.answer }}</div>
                    <div v-if="item.explanation" class="quiz-explain">原文：{{ item.explanation }}</div>
                    <div v-if="item.hint" class="quiz-hint">{{ item.hint }}</div>
                    <div class="quiz-actions">
                      <button
                        class="quiz-rate ok"
                        type="button"
                        :disabled="feedbackState[keyOf(idx, item.id)] === 'ok'"
                        @click="rate(idx, item, m.quiz.topic, true)"
                      >会了</button>
                      <button
                        class="quiz-rate no"
                        type="button"
                        :disabled="feedbackState[keyOf(idx, item.id)] === 'ok'"
                        @click="rate(idx, item, m.quiz.topic, false)"
                      >没会，记下来</button>
                      <span v-if="feedbackState[keyOf(idx, item.id)] === 'ok'" class="quiz-saved">已记入学习进度</span>
                      <span v-else-if="feedbackState[keyOf(idx, item.id)] === 'fail'" class="quiz-failed">记录失败，可重试</span>
                    </div>
                  </div>
                </div>
              </div>

              <div v-if="m.studyPlan && m.studyPlan.schedule" class="attach-block study-block">
                <div class="attach-title">
                  <el-icon><Calendar /></el-icon>
                  {{ m.studyPlan.days }} 天学习计划 · {{ m.studyPlan.topic }}
                </div>
                <div v-for="d in m.studyPlan.schedule" :key="d.day" class="plan-day">
                  <div class="plan-head">
                    <span class="plan-day-no">D{{ d.day }}</span>
                    <span class="plan-phase">{{ d.phase }}</span>
                    <span class="plan-goal">{{ d.goal }}</span>
                  </div>
                  <ul class="plan-tasks">
                    <li v-for="(t, ti) in d.tasks" :key="ti">{{ t }}</li>
                  </ul>
                  <div v-if="d.review_days && d.review_days.length" class="plan-review">
                    回顾 D{{ d.review_days.join(' / D') }}
                  </div>
                  <div class="plan-check">{{ d.checkpoint }}</div>
                </div>
                <div v-if="m.studyPlan.resources && m.studyPlan.resources.length" class="plan-res">
                  站内配套：
                  <a
                    v-for="r in m.studyPlan.resources"
                    :key="r.resource_id"
                    class="plan-res-link"
                    @click="goResource(r.resource_id)"
                  >#{{ r.resource_id }} {{ r.title }}</a>
                </div>
                <div v-else class="study-empty">站内暂未找到配套资料（计划不含虚构资源）</div>
              </div>

              <div v-if="m.outline && m.outline.sections && m.outline.sections.length" class="attach-block study-block">
                <div class="attach-title"><el-icon><Collection /></el-icon> 知识大纲 · {{ m.outline.topic }}</div>
                <div v-for="(sec, si) in m.outline.sections" :key="si" class="outline-sec">
                  <div class="outline-title">{{ sec.title }}</div>
                  <div v-for="(p, pi) in sec.points" :key="pi" class="outline-point">
                    · {{ p.text }}<span v-if="p.ref" class="ref-inline">[{{ p.ref }}]</span>
                  </div>
                </div>
              </div>

              <div v-if="m.suggestions && m.suggestions.length && !streaming" class="suggest-row">
                <button
                  v-for="(s, si) in m.suggestions"
                  :key="si"
                  class="suggest-chip"
                  type="button"
                  @click="send(s)"
                >{{ s }}</button>
              </div>

              <!-- 推荐资源 -->
              <div v-if="m.resources && m.resources.length" class="attach-block">
                <div class="attach-title">
                  <el-icon><Promotion /></el-icon> 推荐资料
                </div>
                <div class="resource-list">
                  <div
                    v-for="r in m.resources"
                    :key="r.resource_id"
                    class="resource-card"
                    @click="r.resource_id && goResource(r.resource_id)"
                  >
                    <div class="res-cover">
                      <img
                        v-if="r.cover_url"
                        :src="r.cover_url"
                        :alt="r.title"
                        @error="onCoverError($event)"
                      />
                      <div v-else class="res-cover-fallback">
                        <el-icon><Document /></el-icon>
                      </div>
                    </div>
                    <div class="res-info">
                      <div class="res-title">{{ r.title }}</div>
                      <div class="res-meta">
                        <span v-if="r.category" class="res-tag">{{ r.category }}</span>
                        <span v-if="r.source" class="res-source">{{ r.source }}</span>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 联网来源：与站内来源分渠道展示（必须独立于「推荐资料」条件，否则无资源时连降级提示都不显示） -->
              <div v-if="m.webSources && m.webSources.length" class="attach-block">
                <div class="attach-title">
                  <el-icon><Link /></el-icon> 联网来源
                </div>
                <div class="source-list">
                  <a
                    v-for="(w, i) in m.webSources"
                    :key="i"
                    class="source-item clickable"
                    :href="w.url"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <div class="source-head">
                      <el-icon class="source-icon"><Link /></el-icon>
                      <span class="source-title">{{ w.title || w.url }}</span>
                      <el-icon class="source-arrow"><TopRight /></el-icon>
                    </div>
                  </a>
                </div>
              </div>

              <div v-if="m.notice" class="msg-notice">⚠ {{ m.notice }}</div>

              <div v-if="m.reasoning" class="reasoning-block">
                <div class="reasoning-head" @click="toggleReasoning(idx)">
                  <el-icon><CaretRight /></el-icon>
                  <span>思考过程</span>
                </div>
                <pre v-show="expandedReasoning[idx]" class="reasoning-text">{{ m.reasoning }}</pre>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 输入框 -->
      <div class="composer">
        <!-- 快捷指令面板：输入 / 开头时出现 -->
        <div v-if="cmdMatches.length" class="cmd-panel">
          <button
            v-for="(c, i) in cmdMatches"
            :key="c.name"
            class="cmd-item"
            :class="{ active: i === cmdIndex }"
            type="button"
            @click="pickCommand(c)"
          >
            <span class="cmd-name">{{ c.name }}</span>
            <span class="cmd-desc">{{ c.desc }}</span>
          </button>
        </div>
        <!-- 工具条：思考模式开关 + 运行时状态 -->
        <div class="composer-toolbar">
          <button
            class="think-toggle"
            :class="{ active: thinking }"
            type="button"
            :disabled="streaming"
            :title="thinking ? '已开启深度思考，回答更准但更慢' : '开启后模型先推理再回答'"
            @click="thinking = !thinking"
          >
            <el-icon><MagicStick /></el-icon>
            <span>{{ thinking ? '深度思考' : '普通模式' }}</span>
          </button>
          <select
            v-if="thinking"
            v-model="reasoningEffort"
            class="effort-select"
            :disabled="streaming"
            title="思考强度"
          >
            <option value="low">低</option>
            <option value="high">高</option>
            <option value="max">最大</option>
          </select>
          <span v-if="statsText" class="stats-text" :title="statsText">{{ statsText }}</span>
        </div>
        <div class="composer-inner">
          <textarea
            v-model="input"
            class="composer-input"
            rows="1"
            :disabled="streaming"
            placeholder="输入问题，Enter 发送；输入 / 查看快捷指令"
            @keydown="onKeydown"
          ></textarea>
          <button
            class="send-btn"
            type="button"
            :disabled="streaming || !input.trim()"
            @click="send()"
          >
            <el-icon v-if="!streaming"><Promotion /></el-icon>
            <span v-else>生成中…</span>
          </button>
        </div>
        <div class="composer-tip">AI 回答由检索结果生成，仅供参考；限流 10 次/分钟</div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, nextTick, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  getConversations,
  createConversation,
  getMessages,
  deleteConversation,
  chatStream,
  sendStudyFeedback
} from '@/api/ai'
import { getResourceDetail } from '@/api/resource'
import { filterCommands, parseCommand } from '@/utils/aiCommands'

const route = useRoute()
const router = useRouter()

const conversations = ref([])
const currentId = ref(null)
const messages = ref([])
const input = ref('')
const streaming = ref(false)
const loadingConv = ref(false)
const sidebarOpen = ref(false)

const contextResourceId = ref(null)
const contextResourceTitle = ref('')

const messagesEl = ref(null)

// ---------- 思考模式 / 运行时状态 ----------
const thinking = ref(false)
const reasoningEffort = ref('high')
const lastStats = ref(null)
const notice = ref('')
const expandedReasoning = ref({})

// ---------- 学习卡片交互（与悬浮窗同一套状态口径） ----------
const revealed = ref({})
const feedbackState = ref({})
function keyOf(msgIdx, itemId) {
  return `${msgIdx}:${itemId}`
}
function isRevealed(msgIdx, itemId) {
  return !!revealed.value[keyOf(msgIdx, itemId)]
}
function reveal(msgIdx, itemId) {
  revealed.value = { ...revealed.value, [keyOf(msgIdx, itemId)]: true }
}
async function rate(msgIdx, item, topic, mastered) {
  let ok = false
  try {
    const res = await sendStudyFeedback({
      topic: topic || '该知识点',
      item_id: item.id,
      mastered,
      conversation_id: currentId.value || undefined
    })
    ok = !!(res && res.saved)
  } catch (e) {
    ok = false
  }
  feedbackState.value = {
    ...feedbackState.value,
    [keyOf(msgIdx, item.id)]: ok ? 'ok' : 'fail'
  }
}
watch(currentId, () => {
  revealed.value = {}
  feedbackState.value = {}
})

const statsText = computed(() => {
  const s = lastStats.value
  if (!s) return ''
  const parts = []
  if (s.turn) parts.push(`第 ${s.turn} 轮`)
  if (s.context_messages) {
    const tok = s.context_tokens_est ? ` / ~${s.context_tokens_est} tok` : ''
    parts.push(`上下文 ${s.context_messages} 条${tok}`)
  }
  if (s.has_usage && (s.input_tokens || s.output_tokens)) {
    parts.push(`本次 ${s.input_tokens}→${s.output_tokens} tok`)
  }
  if (s.reasoning_effort && s.thinking) parts.push(`思考 ${s.reasoning_effort}`)
  // 本轮路由分支（后端 stats.route_label）：让用户知道这轮走的是哪条路径
  if (s.route_label) parts.push(`分支 ${s.route_label}`)
  return parts.join(' · ')
})

function toggleReasoning(idx) {
  expandedReasoning.value = {
    ...expandedReasoning.value,
    [idx]: !expandedReasoning.value[idx]
  }
}

// ---------- 快捷指令 ----------
const cmdIndex = ref(0)
const cmdMatches = computed(() => filterCommands(input.value))

function onKeydown(e) {
  const list = cmdMatches.value
  if (list.length) {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      cmdIndex.value = (cmdIndex.value + 1) % list.length
      return
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault()
      cmdIndex.value = (cmdIndex.value - 1 + list.length) % list.length
      return
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      pickCommand(list[cmdIndex.value])
      return
    }
    if (e.key === 'Escape') {
      input.value = ''
      return
    }
  }
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    send()
  }
}

function pickCommand(cmd) {
  cmdIndex.value = 0
  if (cmd.type === 'local') {
    runLocal(cmd)
    return
  }
  input.value = cmd.name + ' '
}

function runLocal(cmd) {
  switch (cmd.action) {
    case 'help':
      input.value = '/'
      break
    case 'new':
      handleNewChat()
      input.value = ''
      break
    case 'clear':
      input.value = ''
      break
    case 'thinking':
      thinking.value = !thinking.value
      input.value = ''
      break
    case 'fullscreen':
      ElMessage.info('已经在专注模式页面')
      break
  }
}

async function runSemantic(cmd, arg) {
  if (cmd.command === 'resource') {
    const m = String(arg || '').match(/^(\d+)\s*([\s\S]*)$/)
    if (!m) {
      ElMessage.warning('用法：/资料 <ID> [问题]，例如 /资料 42 讲讲重点')
      return
    }
    const id = Number(m[1])
    contextResourceId.value = id
    contextResourceTitle.value = `资料 #${id}`
    const rest = (m[2] || '').trim()
    if (rest) {
      input.value = ''
      await send(rest)
    }
    return
  }
  if (cmd.command === 'compact') {
    input.value = ''
    await send('压缩当前会话上下文', { command: 'compact' })
    return
  }
  if (!arg) {
    input.value = cmd.name + ' '
    return
  }
  input.value = ''
  await send(arg, { command: cmd.command })
}

const exampleQuestions = [
  '伴随矩阵的秩有什么性质？',
  '操作系统常见的进程调度算法有哪些？',
  '帮我推荐线性代数的学习资源',
  '/出题 测一下进程调度',
  '/计划 考研 408 复习 14 天',
  '/梳理 线性代数的知识框架'
]

function formatTime(s) {
  if (!s) return ''
  // 后端时间统一为 ISO 形态（2026-12-07T18:30:00），先把 T 换成空格再截 MM-DD HH:MM
  return String(s).replace('T', ' ').slice(5, 16)
}

// 安全的轻量 Markdown：先转义 HTML，再处理 **粗体** 与 `行内代码`，换行靠 white-space: pre-wrap
function renderContent(text) {
  if (!text) return ''
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    // [1] / [2] 是站内引用编号，与「引用来源」卡片一一对应
    .replace(/\[(\d{1,2})\]/g, '<span class="ref-badge">$1</span>')
}

function goResource(id) {
  if (!id) return
  router.push(`/resource/${id}`)
}

function onCoverError(e) {
  const img = e.target
  img.style.display = 'none'
  const fallback = img.parentElement.querySelector('.res-cover-fallback')
  if (fallback) fallback.style.display = 'flex'
}

// ---------- 会话 ----------
async function loadConversations() {
  loadingConv.value = true
  try {
    const list = await getConversations()
    conversations.value = list || []
    if (currentId.value && !conversations.value.some((c) => c.id === currentId.value)) {
      currentId.value = null
    }
    if (!currentId.value && conversations.value.length) {
      selectConversation(conversations.value[0].id)
    }
  } catch (e) {
    ElMessage.error(e?.message || '加载会话失败')
  } finally {
    loadingConv.value = false
  }
}

async function selectConversation(id) {
  currentId.value = id
  sidebarOpen.value = false
  messages.value = []
  try {
    const list = await getMessages(id)
    messages.value = (list || []).map((m) => ({
      role: m.role,
      content: m.content || '',
      sources: m.sources ? parseJson(m.sources) : [],
      resources: m.resources ? parseJson(m.resources) : [],
      // 历史消息不落 web_sources / stats / 学习卡片（表里没存），给默认值保持渲染一致
      webSources: [],
      reasoning: '',
      notice: '',
      stats: null,
      quiz: null,
      studyPlan: null,
      outline: null,
      suggestions: []
    }))
    jumpToBottom()
  } catch (e) {
    ElMessage.error(e?.message || '加载消息失败')
  }
}

function parseJson(v) {
  if (Array.isArray(v)) return v
  if (!v) return []
  try {
    return JSON.parse(v)
  } catch (e) {
    return []
  }
}

async function handleNewChat() {
  currentId.value = null
  messages.value = []
  sidebarOpen.value = false
  // 不立即创建空会话：首条消息发送时再创建，避免产生空会话
}

async function handleDelete(id) {
  try {
    await ElMessageBox.confirm('确定删除这个对话吗？', '提示', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning'
    })
  } catch (e) {
    return
  }
  try {
    await deleteConversation(id)
    conversations.value = conversations.value.filter((c) => c.id !== id)
    if (currentId.value === id) {
      currentId.value = null
      messages.value = []
      if (conversations.value.length) selectConversation(conversations.value[0].id)
    }
    ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error(e?.message || '删除失败')
  }
}

function clearContext() {
  contextResourceId.value = null
  contextResourceTitle.value = ''
  // 同步清除地址栏 query
  router.replace({ path: '/ai' })
}

// ---------- 发送 ----------
async function send(text, options = {}) {
  if (streaming.value) return
  const question = (text != null ? text : input.value).trim()
  if (!question) return
  input.value = ''

  // 确保存在会话
  if (!currentId.value) {
    try {
      const conv = await createConversation('新对话')
      currentId.value = conv.id
      conversations.value.unshift({ id: conv.id, title: conv.title, updated_at: '' })
    } catch (e) {
      ElMessage.error(e?.message || '创建会话失败')
      return
    }
  }

  const userMsg = { role: 'user', content: question }
  const aiMsg = {
    role: 'assistant',
    content: '',
    sources: [],
    resources: [],
    webSources: [],
    reasoning: '',
    notice: '',
    stats: null,
    quiz: null,
    studyPlan: null,
    outline: null,
    suggestions: []
  }
  const isCompact = options.command === 'compact'
  if (!isCompact) messages.value.push(userMsg, aiMsg)
  streaming.value = true
  notice.value = ''
  jumpToBottom()

  try {
    await chatStream({
      question,
      conversation_id: currentId.value,
      resource_id: contextResourceId.value || undefined,
      thinking: thinking.value,
      reasoning_effort: thinking.value ? reasoningEffort.value : undefined,
      command: options.command || undefined,
      onToken: (delta) => {
        aiMsg.content += delta
        autoScroll()
      },
      onReasoning: (delta) => {
        aiMsg.reasoning += delta
      },
      onStats: (s) => {
        lastStats.value = s
        aiMsg.stats = s
      },
      onSources: (src) => {
        aiMsg.sources = src || []
        autoScroll()
      },
      onWebSources: (src) => {
        aiMsg.webSources = src || []
        autoScroll()
      },
      onNotice: (msg) => {
        aiMsg.notice = msg || ''
        notice.value = msg || ''
      },
      onResources: (res) => {
        aiMsg.resources = res || []
        autoScroll()
      },
      onQuiz: (quiz) => {
        aiMsg.quiz = quiz || null
        autoScroll()
      },
      onStudyPlan: (plan) => {
        aiMsg.studyPlan = plan || null
        autoScroll()
      },
      onOutline: (outline) => {
        aiMsg.outline = outline || null
        autoScroll()
      },
      onSuggestions: (items) => {
        aiMsg.suggestions = items || []
        autoScroll()
      },
      onError: (msg) => {
        aiMsg.error = msg
      }
    })
    // 后端可能用首条问题更新了会话标题，刷新列表
    await loadConversations()
    if (options.command === 'compact') {
      if (lastStats.value?.compacted) {
        ElMessage.success(
          `上下文已压缩，摘要 ${lastStats.value.summary_chars || 0} 字`
        )
      } else {
        ElMessage.info('当前会话没有可压缩的上下文')
      }
    }
  } catch (e) {
    if (!aiMsg.error) aiMsg.error = e?.message || '发送失败'
  } finally {
    streaming.value = false
    jumpToBottom()
  }
}

// ---------- 滚动 ----------
function isNearBottom() {
  const el = messagesEl.value
  if (!el) return true
  return el.scrollHeight - el.scrollTop - el.clientHeight < 120
}
function autoScroll() {
  const el = messagesEl.value
  if (!el) return
  if (isNearBottom()) el.scrollTop = el.scrollHeight
}
function jumpToBottom() {
  nextTick(() => {
    const el = messagesEl.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

// ---------- 上下文（来自资源详情页 ?resourceId=） ----------
async function applyContextFromRoute() {
  const rid = route.query.resourceId
  if (!rid) {
    contextResourceId.value = null
    contextResourceTitle.value = ''
    return
  }
  contextResourceId.value = Number(rid) || null
  contextResourceTitle.value = ''
  try {
    const res = await getResourceDetail(contextResourceId.value)
    if (res && res.data && res.data.title) contextResourceTitle.value = res.data.title
  } catch (e) {
    /* 取不到标题就只显示 id */
  }
}

watch(
  () => route.query.resourceId,
  () => applyContextFromRoute()
)

onMounted(async () => {
  await applyContextFromRoute()
  await loadConversations()
})
</script>

<style scoped>
.ai-page {
  height: calc(100vh - var(--header-height));
  display: flex;
  background: transparent;
  overflow: hidden;
}

/* ---------- 侧栏 ---------- */
.ai-sidebar {
  width: 260px;
  flex-shrink: 0;
  background: rgba(255, 255, 255, 0.7);
  backdrop-filter: blur(var(--glass-blur));
  -webkit-backdrop-filter: blur(var(--glass-blur));
  border-right: 1px solid rgba(255, 255, 255, 0.7);
  display: flex;
  flex-direction: column;
}

.sidebar-head {
  padding: var(--space-4);
  border-bottom: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.brand {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-base);
  font-weight: var(--font-semibold);
  color: var(--text-primary);
}

.brand-icon {
  color: var(--accent);
}

.new-chat-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--space-2);
  height: var(--control-height-lg);
  border: none;
  border-radius: var(--radius-sm);
  background: var(--accent);
  color: var(--text-inverse);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  cursor: pointer;
  transition: var(--transition-fast);
}

.new-chat-btn:hover {
  background: var(--accent-dim);
}

.conv-list {
  flex: 1;
  overflow-y: auto;
  padding: var(--space-2);
}

.conv-item {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-3);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: var(--transition-fast);
  margin-bottom: 2px;
}

.conv-item:hover {
  background: var(--bg-hover);
}

.conv-item.active {
  background: var(--info-bg);
}

.conv-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.conv-title {
  font-size: var(--text-sm);
  color: var(--text-primary);
  font-weight: var(--font-medium);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.conv-item.active .conv-title {
  color: var(--accent);
}

.conv-time {
  font-size: var(--text-xs);
  color: var(--text-muted);
}

.conv-del {
  width: 26px;
  height: 26px;
  display: none;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  color: var(--text-muted);
  border-radius: var(--radius-xs);
  cursor: pointer;
  flex-shrink: 0;
}

.conv-item:hover .conv-del {
  display: flex;
}

.conv-del:hover {
  background: var(--danger-bg);
  color: var(--danger);
}

.conv-empty {
  padding: var(--space-6) var(--space-3);
  text-align: center;
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.sidebar-mask {
  display: none;
}

/* ---------- 主区 ---------- */
.ai-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.ai-main-head {
  height: 52px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: 0 var(--space-5);
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-overlay);
  backdrop-filter: blur(12px);
}

.menu-btn {
  display: none;
  width: 36px;
  height: 36px;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-primary);
  cursor: pointer;
}

.ai-main-title {
  display: flex;
  flex-direction: column;
  line-height: 1.3;
}

.ai-main-title > span {
  font-size: var(--text-base);
  font-weight: var(--font-semibold);
  color: var(--text-primary);
}

.ai-main-title > small {
  font-size: var(--text-xs);
  color: var(--text-muted);
}

/* 上下文芯片 */
.context-chip {
  margin: var(--space-3) var(--space-5) 0;
  padding: var(--space-2) var(--space-3);
  display: flex;
  align-items: center;
  gap: var(--space-2);
  background: var(--success-bg);
  border: 1px solid rgba(16, 185, 129, 0.25);
  border-radius: var(--radius-sm);
  font-size: var(--text-sm);
  color: var(--text-secondary);
  align-self: flex-start;
}

.context-chip .el-icon {
  color: var(--success);
}

.chip-close {
  border: none;
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  padding: 2px;
  border-radius: var(--radius-xs);
  display: flex;
}

.chip-close:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

/* ---------- 消息区 ---------- */
.messages {
  flex: 1;
  overflow-y: auto;
  padding: var(--space-6) var(--space-5);
}

/* 欢迎空态 */
.welcome {
  max-width: 720px;
  margin: 0 auto;
  padding-top: var(--space-10);
}

.welcome-hero {
  text-align: center;
  margin-bottom: var(--space-8);
}

.welcome-avatar {
  width: 56px;
  height: 56px;
  margin: 0 auto var(--space-4);
  border-radius: var(--radius-lg);
  background: var(--gradient-brand);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: var(--shadow-accent);
}

.welcome-hero h2 {
  font-size: var(--heading-2);
  margin-bottom: var(--space-2);
}

.welcome-hero p {
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: var(--leading-relaxed);
}

.example-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: var(--space-3);
}

.example-card {
  display: flex;
  align-items: flex-start;
  gap: var(--space-2);
  padding: var(--space-4);
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  border-radius: var(--radius);
  cursor: pointer;
  text-align: left;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  transition: var(--transition-fast);
  font-family: inherit;
}

.example-card:hover {
  border-color: var(--accent);
  color: var(--accent);
  box-shadow: var(--shadow);
  transform: translateY(-1px);
}

.example-icon {
  color: var(--accent);
  flex-shrink: 0;
  margin-top: 2px;
}

/* 单条消息 */
.msg {
  display: flex;
  gap: var(--space-3);
  margin-bottom: var(--space-6);
  max-width: 820px;
}

.msg-user {
  margin-left: auto;
  flex-direction: row-reverse;
}

.msg-avatar {
  width: 36px;
  height: 36px;
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-size: 18px;
}

.avatar-ai {
  background: var(--gradient-brand);
  color: #fff;
}

.avatar-user {
  background: var(--bg-hover);
  color: var(--text-secondary);
}

.msg-body {
  min-width: 0;
  max-width: 100%;
}

.msg-name {
  font-size: var(--text-xs);
  color: var(--text-muted);
  margin-bottom: var(--space-1);
  font-weight: var(--font-medium);
}

.msg-user .msg-name {
  text-align: right;
}

.bubble {
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius);
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  line-height: var(--leading-relaxed);
}

.msg-user .bubble {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-inverse);
}

.bubble-error {
  border-color: var(--danger);
}

.msg-content {
  white-space: pre-wrap;
  word-break: break-word;
  font-size: var(--text-base);
  color: var(--text-primary);
}

.msg-user .msg-content {
  color: var(--text-inverse);
}

.msg-content :deep(code) {
  background: var(--bg-hover);
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  font-family: var(--font-mono);
  font-size: 0.9em;
}

.msg-user .msg-content :deep(code) {
  background: rgba(255, 255, 255, 0.2);
}

.msg-content :deep(strong) {
  font-weight: var(--font-semibold);
}

.cursor {
  display: inline-block;
  color: var(--accent);
  animation: blink 1s step-end infinite;
  margin-left: 1px;
}

@keyframes blink {
  50% { opacity: 0; }
}

.msg-error {
  margin-top: var(--space-2);
  padding: var(--space-2) var(--space-3);
  background: var(--danger-bg);
  border-radius: var(--radius-xs);
  font-size: var(--text-sm);
  color: var(--danger);
}

/* 引用 / 推荐区块 */
.attach-block {
  margin-top: var(--space-3);
  padding-top: var(--space-3);
  border-top: 1px dashed var(--border-default);
}

.attach-title {
  display: flex;
  align-items: center;
  gap: var(--space-1);
  font-size: var(--text-xs);
  font-weight: var(--font-semibold);
  color: var(--text-muted);
  margin-bottom: var(--space-2);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.source-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.source-item {
  padding: var(--space-2) var(--space-3);
  background: var(--bg-deep);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  transition: var(--transition-fast);
}

.source-item.clickable {
  cursor: pointer;
}

.source-item.clickable:hover {
  border-color: var(--accent);
  background: var(--info-bg);
}

.source-head {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.source-icon {
  color: var(--accent);
  flex-shrink: 0;
  font-size: 14px;
}

.source-title {
  flex: 1;
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-arrow {
  color: var(--text-muted);
  flex-shrink: 0;
}

.source-snippet {
  margin-top: var(--space-1);
  font-size: var(--text-xs);
  color: var(--text-secondary);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* 推荐资源卡片 */
.resource-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: var(--space-2);
}

.resource-card {
  display: flex;
  gap: var(--space-2);
  padding: var(--space-2);
  background: var(--bg-deep);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: var(--transition-fast);
}

.resource-card:hover {
  border-color: var(--accent);
  box-shadow: var(--shadow);
  transform: translateY(-1px);
}

.res-cover {
  width: 48px;
  height: 48px;
  border-radius: var(--radius-xs);
  overflow: hidden;
  flex-shrink: 0;
  background: var(--bg-hover);
  display: flex;
  align-items: center;
  justify-content: center;
}

.res-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.res-cover-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-muted);
  display: none;
}

.res-info {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
}

.res-title {
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.res-meta {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-xs);
  color: var(--text-muted);
}

.res-tag {
  padding: 0 6px;
  background: var(--info-bg);
  color: var(--accent);
  border-radius: var(--radius-xs);
}

.res-source {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 快捷指令面板 ---------- */
.cmd-panel {
  margin-bottom: 8px;
  max-height: 240px;
  overflow: auto;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-overlay);
  box-shadow: var(--shadow);
}
.cmd-item {
  display: flex;
  align-items: baseline;
  gap: 10px;
  width: 100%;
  padding: 8px 12px;
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.cmd-item.active,
.cmd-item:hover {
  background: var(--info-bg);
}
.cmd-name {
  font-weight: var(--font-semibold);
  color: var(--accent);
  font-size: 13px;
}
.cmd-desc {
  font-size: 12px;
  color: var(--text-muted);
}

/* ---------- 思考开关 / 状态条 ---------- */
.composer-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 2px 8px;
  flex-wrap: wrap;
}
.think-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border: 1px solid var(--border-default);
  border-radius: 999px;
  background: transparent;
  color: var(--text-muted);
  font-size: 12px;
  cursor: pointer;
  transition: var(--transition-fast);
}
.think-toggle.active {
  border-color: var(--accent);
  background: var(--info-bg);
  color: var(--accent);
}
.think-toggle:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.effort-select {
  font-size: 12px;
  color: var(--text-secondary);
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  padding: 2px 4px;
}
.stats-text {
  margin-left: auto;
  font-size: 12px;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* ---------- 降级提示 / 思考过程 ---------- */
.msg-notice {
  margin-top: 8px;
  padding: 6px 10px;
  background: var(--warning-bg, #fff7e6);
  color: var(--warning-text, #ad6800);
  border-radius: var(--radius-xs);
  font-size: 12px;
}
.reasoning-block {
  margin-top: 8px;
  border: 1px dashed var(--border-subtle);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.reasoning-head {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 6px 10px;
  font-size: 12px;
  color: var(--text-muted);
  cursor: pointer;
  user-select: none;
}
.reasoning-text {
  margin: 0;
  padding: 6px 10px 10px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 240px;
  overflow: auto;
  font-family: inherit;
}

/* ---------- 输入框 ---------- */
.composer {
  flex-shrink: 0;
  padding: var(--space-3) var(--space-5) var(--space-4);
  border-top: 1px solid var(--border-subtle);
  background: var(--bg-overlay);
  backdrop-filter: blur(12px);
}

.composer-inner {
  max-width: 820px;
  margin: 0 auto;
  display: flex;
  align-items: flex-end;
  gap: var(--space-2);
  background: rgba(255, 255, 255, 0.85);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border: 1px solid rgba(255, 255, 255, 0.9);
  border-radius: var(--radius-lg);
  padding: var(--space-2);
  box-shadow: 0 10px 30px rgba(41, 58, 130, 0.1);
  transition: var(--transition-fast);
}

.composer-inner:focus-within {
  border-color: rgba(74, 107, 255, 0.45);
  box-shadow: 0 0 0 4px rgba(74, 107, 255, 0.1), 0 10px 30px rgba(41, 58, 130, 0.1);
}

.composer-input {
  flex: 1;
  border: none;
  outline: none;
  resize: none;
  background: transparent;
  font-family: inherit;
  font-size: var(--text-base);
  color: var(--text-primary);
  line-height: var(--leading-normal);
  padding: var(--space-2) var(--space-2);
  max-height: 160px;
}

.composer-input::placeholder {
  color: var(--text-muted);
}

.composer-input:disabled {
  cursor: not-allowed;
}

.send-btn {
  height: var(--control-height-lg);
  padding: 0 var(--space-4);
  border: none;
  border-radius: var(--radius-sm);
  background: var(--accent);
  color: var(--text-inverse);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: var(--space-1);
  transition: var(--transition-fast);
  flex-shrink: 0;
}

.send-btn:hover:not(:disabled) {
  background: var(--accent-dim);
}

.send-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.composer-tip {
  max-width: 820px;
  margin: var(--space-1) auto 0;
  font-size: var(--text-xs);
  color: var(--text-muted);
  text-align: center;
}

/* ---------- 响应式 ---------- */
@media (max-width: 767px) {
  .ai-page {
    height: calc(100vh - var(--header-height));
  }

  .ai-sidebar {
    position: fixed;
    top: var(--header-height);
    left: 0;
    bottom: 0;
    z-index: var(--z-overlay);
    transform: translateX(-100%);
    transition: transform var(--transition);
    box-shadow: var(--shadow-lg);
  }

  .ai-sidebar.is-open {
    transform: translateX(0);
  }

  .sidebar-mask {
    display: block;
    position: fixed;
    inset: var(--header-height) 0 0 0;
    background: rgba(0, 0, 0, 0.35);
    z-index: calc(var(--z-overlay) - 1);
  }

  .menu-btn {
    display: flex;
  }

  .messages {
    padding: var(--space-4) var(--space-3);
  }

  .example-grid {
    grid-template-columns: 1fr;
  }

  .msg {
    margin-bottom: var(--space-4);
  }

  .welcome {
    padding-top: var(--space-7);
  }

  .composer {
    padding: var(--space-2) var(--space-3) var(--space-3);
  }
}

/* ---------- 辅助学习卡片（与悬浮窗同一套视觉） ---------- */
.study-block {
  border-top: 1px dashed rgba(127, 127, 127, 0.25);
  padding-top: 8px;
}
.study-empty {
  font-size: 12px;
  opacity: 0.72;
  line-height: 1.6;
}
.quiz-item {
  margin: 8px 0;
  padding: 8px 10px;
  border: 1px solid rgba(127, 127, 127, 0.18);
  border-radius: 10px;
  background: rgba(127, 127, 127, 0.06);
}
.quiz-q {
  font-size: 13px;
  line-height: 1.65;
  word-break: break-word;
}
.quiz-no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  margin-right: 6px;
  border-radius: 50%;
  font-size: 11px;
  background: var(--el-color-primary, #4a6bff);
  color: #fff;
}
.quiz-btn,
.quiz-rate {
  margin-top: 6px;
  padding: 3px 10px;
  font-size: 12px;
  border: 1px solid rgba(127, 127, 127, 0.3);
  border-radius: 999px;
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.quiz-btn:hover,
.quiz-rate:hover:not(:disabled) {
  border-color: var(--el-color-primary, #4a6bff);
}
.quiz-rate {
  margin-right: 6px;
}
.quiz-rate.ok:hover:not(:disabled) {
  color: #2e9e5b;
  border-color: #2e9e5b;
}
.quiz-rate.no:hover:not(:disabled) {
  color: #d97706;
  border-color: #d97706;
}
.quiz-rate:disabled {
  opacity: 0.45;
  cursor: default;
}
.quiz-answer {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.65;
}
.quiz-a strong {
  color: var(--el-color-primary, #4a6bff);
}
.quiz-explain,
.quiz-hint {
  margin-top: 4px;
  opacity: 0.72;
  word-break: break-word;
}
.quiz-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px;
}
.quiz-saved {
  font-size: 11px;
  color: #2e9e5b;
}
.quiz-failed {
  font-size: 11px;
  color: #d97706;
}
.plan-day {
  padding: 8px 0;
  border-bottom: 1px dashed rgba(127, 127, 127, 0.2);
}
.plan-day:last-of-type {
  border-bottom: none;
}
.plan-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}
.plan-day-no {
  padding: 1px 7px;
  border-radius: 6px;
  background: var(--el-color-primary, #4a6bff);
  color: #fff;
  font-weight: 600;
}
.plan-phase {
  font-weight: 600;
}
.plan-goal {
  opacity: 0.78;
}
.plan-tasks {
  margin: 5px 0 3px;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
}
.plan-review,
.plan-check {
  font-size: 11px;
  opacity: 0.7;
}
.plan-res {
  margin-top: 8px;
  font-size: 12px;
}
.plan-res-link {
  margin-right: 8px;
  color: var(--el-color-primary, #4a6bff);
  cursor: pointer;
}
.outline-sec {
  margin-bottom: 8px;
}
.outline-title {
  font-size: 12px;
  font-weight: 600;
}
.outline-point {
  padding-left: 8px;
  font-size: 12px;
  line-height: 1.7;
  opacity: 0.85;
}
.ref-inline,
.source-ref {
  margin-left: 4px;
  font-size: 11px;
  color: var(--el-color-primary, #4a6bff);
}
.source-ref {
  margin: 0 6px 0 2px;
  padding: 0 5px;
  border: 1px solid var(--el-color-primary, #4a6bff);
  border-radius: 6px;
}
/* v-html 生成的内容没有 scoped 属性，必须走 :deep */
.msg-content :deep(.ref-badge) {
  display: inline-block;
  min-width: 14px;
  margin: 0 2px;
  padding: 0 3px;
  border-radius: 4px;
  font-size: 11px;
  text-align: center;
  color: var(--el-color-primary, #4a6bff);
  border: 1px solid var(--el-color-primary, #4a6bff);
}
.suggest-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed rgba(127, 127, 127, 0.25);
}
.suggest-chip {
  padding: 4px 10px;
  font-size: 12px;
  border: 1px solid rgba(127, 127, 127, 0.3);
  border-radius: 999px;
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.suggest-chip:hover {
  border-color: var(--el-color-primary, #4a6bff);
  color: var(--el-color-primary, #4a6bff);
}
</style>
