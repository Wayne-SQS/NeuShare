<template>
  <div class="ai-settings-page">
    <div class="info-card">
      <div class="card-header">
        <span>AI 助手设置</span>
      </div>

      <el-alert
        type="info"
        :closable="false"
        class="byok-tip"
        show-icon
        title="为什么要填自己的 Key？"
        description="默认情况下 AI 助手使用平台统一配置的额度。填入你自己的 API Key 后，对话将消耗你自己的额度，额度消耗不受平台限制。Key 加密存储在服务端，页面上永远只显示掩码。"
      />

      <el-form label-width="120px" class="ai-form">
        <el-form-item label="DeepSeek Key">
          <el-input
            v-model="form.deepseekKey"
            type="password"
            show-password
            placeholder="粘贴 sk- 开头的 DeepSeek API Key"
            autocomplete="off"
          />
          <div class="key-status">
            <el-tag v-if="status.hasDeepseekKey" type="success" size="small">
              已配置 {{ status.deepseekKeyMasked }}
            </el-tag>
            <el-tag v-else type="info" size="small">未配置（使用平台 Key）</el-tag>
            <el-button
              v-if="status.hasDeepseekKey"
              link
              type="danger"
              size="small"
              @click="handleClear('deepseek')"
            >清除</el-button>
          </div>
        </el-form-item>

        <el-form-item label="Tavily Key">
          <el-input
            v-model="form.tavilyKey"
            type="password"
            show-password
            placeholder="粘贴 tvly- 开头的 Tavily API Key（联网搜索）"
            autocomplete="off"
          />
          <div class="key-status">
            <el-tag v-if="status.hasTavilyKey" type="success" size="small">
              已配置 {{ status.tavilyKeyMasked }}
            </el-tag>
            <el-tag v-else type="info" size="small">未配置（使用平台 Key）</el-tag>
            <el-button
              v-if="status.hasTavilyKey"
              link
              type="danger"
              size="small"
              @click="handleClear('tavily')"
            >清除</el-button>
          </div>
        </el-form-item>

        <el-form-item>
          <el-button type="primary" :loading="saving" @click="handleSave">
            保存配置
          </el-button>
          <span class="tip">留空保存 = 不改动对应字段</span>
        </el-form-item>
      </el-form>

      <el-divider />

      <div class="apply-note">
        <p><strong>去哪里拿 Key：</strong></p>
        <p>DeepSeek：platform.deepseek.com → API Keys（sk- 开头）</p>
        <p>Tavily：app.tavily.com → API Keys（tvly- 开头，免费额度每月 1000 次）</p>
        <p><strong>生效方式：</strong>保存后下一次对话立即生效。</p>
      </div>

      <el-divider />

      <!-- ---------------- 跨会话长期记忆 ---------------- -->
      <div class="memory-section">
        <div class="memory-head">
          <div class="memory-title">
            AI 记忆
            <span class="memory-sub">跨会话生效 · 共 {{ memories.length }} 条</span>
          </div>
          <div class="memory-actions">
            <el-button size="small" type="primary" plain @click="showAdd = !showAdd">
              {{ showAdd ? '收起' : '+ 添加记忆' }}
            </el-button>
            <el-button
              size="small"
              type="danger"
              plain
              :disabled="!memories.length"
              @click="handleClearAll"
            >全部清空</el-button>
          </div>
        </div>

        <el-alert
          type="info"
          :closable="false"
          show-icon
          class="memory-tip"
          title="每次新对话开始时，AI 会读取这些记忆，让它记得你的目标和习惯。"
          description="记忆只存在你自己的账号下，可随时编辑、停用或删除；停用后保留但不参与对话。"
        />

        <!-- 添加 -->
        <div v-if="showAdd" class="memory-add">
          <el-select v-model="addForm.category" size="small" style="width: 120px">
            <el-option
              v-for="c in categories"
              :key="c.value"
              :label="c.label"
              :value="c.value"
            />
          </el-select>
          <el-input
            v-model="addForm.content"
            size="small"
            maxlength="100"
            show-word-limit
            placeholder="例如：我准备考研 408，喜欢先看代码再看原理"
            @keyup.enter="handleAdd"
          />
          <el-button size="small" type="primary" :loading="adding" @click="handleAdd">
            添加
          </el-button>
        </div>

        <!-- 筛选 -->
        <div class="memory-filter">
          <el-radio-group v-model="filters.category" size="small" @change="loadMemories">
            <el-radio-button value="">全部</el-radio-button>
            <el-radio-button v-for="c in categories" :key="c.value" :value="c.value">
              {{ c.label }}
            </el-radio-button>
          </el-radio-group>
          <el-input
            v-model="filters.keyword"
            size="small"
            placeholder="搜索记忆"
            clearable
            style="width: 160px"
            @keyup.enter="loadMemories"
            @clear="loadMemories"
          />
        </div>

        <!-- 列表 -->
        <div v-if="loading" class="memory-empty">加载中…</div>
        <div v-else-if="!memories.length" class="memory-empty">
          还没有记忆。多和 AI 聊几次，它会自动记住你的目标与偏好；也可以手动添加。
        </div>
        <div v-else class="memory-list">
          <div
            v-for="m in memories"
            :key="m.id"
            class="memory-item"
            :class="{ 'is-disabled': !m.enabled }"
          >
            <el-tag :type="tagType(m.category)" size="small" effect="light" class="memory-tag">
              {{ m.category_label }}
            </el-tag>

            <template v-if="editingId === m.id">
              <el-input
                v-model="editingText"
                size="small"
                maxlength="100"
                class="memory-edit-input"
                @keyup.enter="saveEdit(m)"
              />
              <el-button size="small" type="primary" link @click="saveEdit(m)">保存</el-button>
              <el-button size="small" link @click="cancelEdit">取消</el-button>
            </template>
            <template v-else>
              <span class="memory-text" :title="m.content" @dblclick="startEdit(m)">
                {{ m.content }}
              </span>
              <span class="memory-time">{{ m.updated_at }}</span>
              <el-switch
                v-model="m.enabled"
                size="small"
                @change="toggle(m)"
              />
              <el-button size="small" link @click="startEdit(m)">编辑</el-button>
              <el-button size="small" link type="danger" @click="remove(m)">删除</el-button>
            </template>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getAiConfig, updateAiConfig } from '@/api/aiConfig'
import {
  getMemories,
  createMemory,
  updateMemory,
  deleteMemory,
  clearMemories
} from '@/api/ai'

const status = reactive({
  hasDeepseekKey: false,
  deepseekKeyMasked: '',
  hasTavilyKey: false,
  tavilyKeyMasked: ''
})

const form = reactive({
  deepseekKey: '',
  tavilyKey: ''
})

const saving = ref(false)

const loadStatus = async () => {
  const res = await getAiConfig()
  if (res?.data) {
    Object.assign(status, res.data)
  }
}

const handleSave = async () => {
  if (!form.deepseekKey.trim() && !form.tavilyKey.trim()) {
    ElMessage.warning('两个输入框都是空的，没有要保存的内容')
    return
  }
  saving.value = true
  try {
    // undefined 字段会被 JSON 序列化丢弃 = 不改动；传 "" = 清除
    const payload = {}
    if (form.deepseekKey.trim()) payload.deepseekKey = form.deepseekKey.trim()
    if (form.tavilyKey.trim()) payload.tavilyKey = form.tavilyKey.trim()
    await updateAiConfig(payload)
    ElMessage.success('已保存，下一次对话生效')
    form.deepseekKey = ''
    form.tavilyKey = ''
    await loadStatus()
  } finally {
    saving.value = false
  }
}

const handleClear = async (which) => {
  const name = which === 'deepseek' ? 'DeepSeek Key' : 'Tavily Key'
  await ElMessageBox.confirm(`确定清除已保存的 ${name} 吗？清除后回到平台统一额度。`, '清除确认', {
    confirmButtonText: '清除',
    cancelButtonText: '取消',
    type: 'warning'
  })
  await updateAiConfig({ [which === 'deepseek' ? 'deepseekKey' : 'tavilyKey']: '' })
  ElMessage.success('已清除')
  await loadStatus()
}

// ---------------- 跨会话长期记忆 ----------------
const categories = [
  { value: 'goal', label: '学习目标' },
  { value: 'preference', label: '偏好习惯' },
  { value: 'progress', label: '学习进度' },
  { value: 'fact', label: '基本信息' }
]

const TAG_TYPES = { goal: 'warning', preference: 'primary', progress: 'success', fact: 'info' }

const memories = ref([])
const loading = ref(false)
const adding = ref(false)
const showAdd = ref(false)
const addForm = reactive({ category: 'preference', content: '' })
const filters = reactive({ category: '', keyword: '' })
const editingId = ref(null)
const editingText = ref('')

const tagType = (c) => TAG_TYPES[c] || 'info'

const loadMemories = async () => {
  loading.value = true
  try {
    const params = {}
    if (filters.category) params.category = filters.category
    if (filters.keyword.trim()) params.keyword = filters.keyword.trim()
    const res = await getMemories(params)
    memories.value = Array.isArray(res?.data) ? res.data : []
  } catch (e) {
    ElMessage.error(e?.message || '加载记忆失败')
    memories.value = []
  } finally {
    loading.value = false
  }
}

const handleAdd = async () => {
  const content = addForm.content.trim()
  if (!content) {
    ElMessage.warning('先写点内容再添加')
    return
  }
  adding.value = true
  try {
    await createMemory(addForm.category, content)
    ElMessage.success('已添加')
    addForm.content = ''
    showAdd.value = false
    await loadMemories()
  } catch (e) {
    ElMessage.error(e?.message || '添加失败')
  } finally {
    adding.value = false
  }
}

const startEdit = (m) => {
  editingId.value = m.id
  editingText.value = m.content
}

const cancelEdit = () => {
  editingId.value = null
  editingText.value = ''
}

const saveEdit = async (m) => {
  const content = editingText.value.trim()
  if (!content) {
    ElMessage.warning('内容不能为空')
    return
  }
  try {
    await updateMemory(m.id, { content })
    m.content = content
    cancelEdit()
    ElMessage.success('已更新')
  } catch (e) {
    ElMessage.error(e?.message || '更新失败')
  }
}

const toggle = async (m) => {
  try {
    await updateMemory(m.id, { enabled: m.enabled })
  } catch (e) {
    m.enabled = !m.enabled // 失败回滚，避免界面显示与后端不一致
    ElMessage.error(e?.message || '切换失败')
  }
}

const remove = async (m) => {
  await ElMessageBox.confirm(`删除这条记忆？\n「${m.content}」`, '删除确认', {
    confirmButtonText: '删除',
    cancelButtonText: '取消',
    type: 'warning'
  })
  try {
    await deleteMemory(m.id)
    memories.value = memories.value.filter((x) => x.id !== m.id)
    ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error(e?.message || '删除失败')
  }
}

const handleClearAll = async () => {
  await ElMessageBox.confirm(
    `确定清空全部 ${memories.length} 条记忆吗？AI 将忘记你的目标和偏好，且无法恢复。`,
    '清空确认',
    { confirmButtonText: '全部清空', cancelButtonText: '取消', type: 'warning' }
  )
  try {
    const res = await clearMemories()
    ElMessage.success(`已清空 ${res?.data?.deleted ?? 0} 条`)
    await loadMemories()
  } catch (e) {
    ElMessage.error(e?.message || '清空失败')
  }
}

onMounted(() => {
  loadStatus()
  loadMemories()
})
</script>

<style scoped>
.ai-settings-page .info-card {
  background: var(--bg-surface);
  border-radius: var(--radius-lg);
  border: 1px solid var(--border-subtle);
  padding: 24px 28px;
}

.card-header {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 20px;
}

.byok-tip {
  margin-bottom: 24px;
}

.key-status {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 8px;
}

.tip {
  margin-left: 12px;
  font-size: 12px;
  color: var(--text-tertiary, #999);
}

.apply-note {
  color: var(--text-secondary);
  font-size: 13px;
  line-height: 1.9;
}

.apply-note p {
  margin: 0;
}

/* ---------------- 记忆区块 ---------------- */
.memory-section {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.memory-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.memory-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.memory-sub {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: var(--text-tertiary, #999);
}

.memory-actions {
  display: flex;
  gap: 8px;
}

.memory-tip {
  margin: 0;
}

.memory-add {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.memory-add .el-input {
  flex: 1;
  min-width: 200px;
}

.memory-filter {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
}

.memory-empty {
  padding: 28px 16px;
  text-align: center;
  font-size: 13px;
  color: var(--text-tertiary, #999);
  background: var(--bg-hover, rgba(0, 0, 0, 0.02));
  border-radius: var(--radius-md, 8px);
}

.memory-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.memory-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md, 8px);
  transition: border-color 0.15s ease;
}

.memory-item:hover {
  border-color: var(--color-primary, #6366f1);
}

.memory-item.is-disabled .memory-text {
  color: var(--text-tertiary, #999);
  text-decoration: line-through;
}

.memory-tag {
  flex: 0 0 auto;
}

.memory-text {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: text;
}

.memory-edit-input {
  flex: 1;
  min-width: 0;
}

.memory-time {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--text-tertiary, #999);
}

@media (max-width: 640px) {
  .memory-item {
    flex-wrap: wrap;
  }

  .memory-text {
    flex-basis: 100%;
    white-space: normal;
  }

  .memory-time {
    display: none;
  }
}
</style>
