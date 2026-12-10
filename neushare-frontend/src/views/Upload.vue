<template>
  <div class="upload-page">
    <div class="container container--form">
      <div class="page-head">
        <div class="page-head__text">
          <span class="breadcrumb">首页 / {{ isEdit ? '编辑资料' : '上传资料' }}</span>
          <h1 class="page-title">{{ isEdit ? '编辑资料' : '上传资料' }}</h1>
          <p class="page-subtitle">
            {{ isEdit ? '修改资料信息后保存，文件内容不会被替换' : '填写资料信息并上传文件，审核通过后即可公开展示' }}
          </p>
        </div>
      </div>

      <div class="upload-card">
        <el-form
          ref="formRef"
          :model="uploadForm"
          :rules="uploadRules"
          label-position="top"
          class="upload-form"
        >
          <el-form-item label="资料标题" prop="title">
            <el-input
              v-model="uploadForm.title"
              placeholder="请输入资料标题"
              maxlength="100"
              show-word-limit
            />
          </el-form-item>

          <el-form-item label="所属分类" prop="categoryId">
            <el-select
              v-model="uploadForm.categoryId"
              placeholder="请选择分类"
              style="width: 100%"
            >
              <el-option
                v-for="category in categories"
                :key="category.id"
                :label="category.name"
                :value="category.id"
              />
            </el-select>
          </el-form-item>

          <!-- V5/V6 结构化归属：决定资料能否被「按课程+教师+学年」精确找到 -->
          <el-form-item label="课程名称">
            <el-select
              v-model="uploadForm.courseName"
              placeholder="选择或输入课程名，如「操作系统」"
              filterable allow-create default-first-option clearable
              style="width: 100%"
              @change="handleCourseChange"
            >
              <el-option v-for="name in courseOptions" :key="name" :label="name" :value="name" />
            </el-select>
          </el-form-item>

          <el-form-item label="授课教师">
            <el-select
              v-model="uploadForm.teacher"
              placeholder="选择或输入教师姓名（选填）"
              filterable allow-create default-first-option clearable
              style="width: 100%"
            >
              <el-option v-for="name in filterOptions.teachers" :key="name" :label="name" :value="name" />
            </el-select>
          </el-form-item>

          <el-form-item label="学年学期">
            <div class="inline-group">
              <el-select v-model="uploadForm.schoolYear" placeholder="学年（选填）" clearable style="flex: 1">
                <el-option v-for="y in schoolYears" :key="y" :label="y" :value="y" />
              </el-select>
              <el-select v-model="uploadForm.term" placeholder="学期（选填）" clearable style="flex: 1">
                <el-option label="春季" value="spring" /><el-option label="夏季" value="summer" />
                <el-option label="秋季" value="autumn" /><el-option label="冬季" value="winter" />
              </el-select>
            </div>
          </el-form-item>

          <el-form-item label="资料类型">
            <el-select v-model="uploadForm.type" placeholder="选择类型" style="width: 100%">
              <el-option label="文档" value="document" /><el-option label="视频" value="video" />
              <el-option label="图片" value="image" /><el-option label="外部链接" value="link" />
              <el-option label="其他" value="other" />
            </el-select>
          </el-form-item>

          <p class="structured-hint">课程、教师、学年学期决定这份资料能否被精确检索到。</p>

          <el-form-item label="资料描述" prop="description">
            <el-input
              v-model="uploadForm.description"
              type="textarea"
              :rows="4"
              placeholder="请输入资料描述，说明适用范围与内容摘要"
              maxlength="500"
              show-word-limit
            />
          </el-form-item>

          <el-form-item v-if="!isEdit" label="上传文件" prop="file">
            <el-upload
              ref="uploadRef"
              class="upload-dragger"
              :auto-upload="false"
              :limit="1"
              :on-change="handleFileChange"
              :on-remove="handleFileRemove"
              :file-list="fileList"
              drag
            >
              <el-icon class="upload-icon"><UploadFilled /></el-icon>
              <div class="upload-text">
                将文件拖到此处，或<em>点击上传</em>
              </div>
              <template #tip>
                <div class="upload-tip">
                  支持 doc, docx, pdf, ppt, pptx, xls, xlsx, zip, rar 等格式，最大 50MB
                </div>
              </template>
            </el-upload>
          </el-form-item>

          <el-form-item v-if="uploadProgress > 0 && uploadProgress < 100" label="上传进度">
            <el-progress :percentage="uploadProgress" :stroke-width="12" :text-inside="true" />
          </el-form-item>

          <el-form-item label="AI 解析授权">
            <div class="ai-parse-box">
              <el-checkbox v-model="uploadForm.allowAiParse">
                允许 AI 解析这份资料
              </el-checkbox>
              <div class="ai-parse-tip">
                勾选后，资料正文会被解析并加入 AI 知识库，AI 助手才能基于它回答、出题、做计划。
                <strong>PDF 会上传至 MinerU 云端解析（第三方服务）</strong>，请确认你有权授权、且不介意上传。
                不勾选时，这份资料的正文完全不进知识库，AI 对它的行为和以前一样：只做站内关键词搜索。
              </div>
            </div>
          </el-form-item>

          <div class="form-actions">
            <el-button type="primary" :loading="submitting" @click="handleSubmit">
              {{ isEdit ? '保存修改' : '提交上传' }}
            </el-button>
            <el-button @click="handleReset">重置</el-button>
          </div>
        </el-form>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getCategories, createResource, updateResource, getResourceDetail, getResourceFilters } from '@/api/resource'
import { getAllCourses } from '@/utils/courseData'

const route = useRoute()
const router = useRouter()

const formRef = ref(null)
const uploadRef = ref(null)
const submitting = ref(false)
const categories = ref([])
const fileList = ref([])
const uploadProgress = ref(0)

const isEdit = computed(() => !!route.params.id)

const filterOptions = reactive({ courses: [], teachers: [] })
const courseCategoryMap = new Map()
getAllCourses().forEach((c) => {
  if (c.categoryId != null && !courseCategoryMap.has(c.name)) courseCategoryMap.set(c.name, c.categoryId)
})
const courseOptions = computed(() =>
  Array.from(new Set([...filterOptions.courses, ...courseCategoryMap.keys()])))
const currentYear = new Date().getFullYear()
const schoolYears = Array.from({ length: 5 }, (_, i) => {
  const start = currentYear - i
  return `${start}-${start + 1}`
})

const uploadForm = reactive({
  title: '',
  courseName: '',
  teacher: '',
  schoolYear: '',
  term: '',
  type: 'document',
  categoryId: '',
  description: '',
  // 发布者授权 AI 解析这份资料的正文（= 是否进知识库）。默认不授权。
  allowAiParse: false,
  file: null
})

const handleCourseChange = (name) => {
  const categoryId = courseCategoryMap.get(name)
  if (categoryId != null && !uploadForm.categoryId) uploadForm.categoryId = categoryId
}

const uploadRules = {
  title: [
    { required: true, message: '请输入资料标题', trigger: 'blur' },
    { min: 2, max: 100, message: '标题长度为2-100个字符', trigger: 'blur' }
  ],
  categoryId: [
    { required: true, message: '请选择分类', trigger: 'change' }
  ],
  description: [
    { required: true, message: '请输入资料描述', trigger: 'blur' }
  ]
}

const fetchFilterOptions = async () => {
  try {
    const res = await getResourceFilters()
    filterOptions.courses = res.data?.courses || []
    filterOptions.teachers = res.data?.teachers || []
  } catch (err) {
    console.error('Failed to fetch filter options:', err)
  }
}

const fetchCategories = async () => {
  try {
    const res = await getCategories()
    categories.value = res.data || []
  } catch (error) {
    console.error('Failed to fetch categories:', error)
  }
}

const fetchResource = async () => {
  if (!isEdit.value) return
  try {
    const res = await getResourceDetail(route.params.id)
    const data = res.data
    uploadForm.title = data.title
    uploadForm.categoryId = data.categoryId
    uploadForm.description = data.description
    uploadForm.courseName = data.courseName || ''
    uploadForm.teacher = data.teacher || ''
    uploadForm.schoolYear = data.schoolYear || ''
    uploadForm.term = data.term || ''
    uploadForm.type = data.type || 'document'
    // 后端 VO 里是 0/1；老响应没有这个字段时按未授权处理（安全默认）
    uploadForm.allowAiParse = Number(data.allowAiParse) === 1
  } catch (error) {
    console.error('Failed to fetch resource:', error)
  }
}

const handleFileChange = (file) => {
  const isValidSize = file.size / 1024 / 1024 < 50
  if (!isValidSize) {
    ElMessage.error('文件大小不能超过 50MB')
    fileList.value = []
    return
  }
  uploadForm.file = file.raw
}

const handleFileRemove = () => {
  uploadForm.file = null
}

const handleSubmit = async () => {
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  if (!isEdit.value && !uploadForm.file) {
    ElMessage.warning('请上传文件')
    return
  }

  submitting.value = true
  try {
    if (isEdit.value) {
      await updateResource({
        id: route.params.id,
        title: uploadForm.title,
        categoryId: uploadForm.categoryId,
        description: uploadForm.description,
        courseName: uploadForm.courseName,
        teacher: uploadForm.teacher,
        schoolYear: uploadForm.schoolYear,
        term: uploadForm.term,
        type: uploadForm.type,
        allowAiParse: uploadForm.allowAiParse ? 1 : 0
      })
      ElMessage.success('修改成功')
    } else {
      const formData = new FormData()
      formData.append('title', uploadForm.title)
      formData.append('categoryId', uploadForm.categoryId)
      formData.append('description', uploadForm.description)
      formData.append('type', uploadForm.type)
      formData.append('courseName', uploadForm.courseName || '')
      formData.append('teacher', uploadForm.teacher || '')
      formData.append('schoolYear', uploadForm.schoolYear || '')
      formData.append('term', uploadForm.term || '')
      formData.append('allowAiParse', uploadForm.allowAiParse ? '1' : '0')
      if (uploadForm.file) {
        formData.append('file', uploadForm.file)
      }
      uploadProgress.value = 0
      await createResource(formData, (progressEvent) => {
        uploadProgress.value = Math.round((progressEvent.loaded * 100) / progressEvent.total)
      })
      uploadProgress.value = 100
      ElMessage.success('上传成功，等待审核')
    }
    router.push('/profile/resources')
  } catch (error) {
    console.error('Failed to submit:', error)
  } finally {
    submitting.value = false
  }
}

const handleReset = () => {
  formRef.value.resetFields()
  fileList.value = []
  uploadForm.file = null
  uploadForm.allowAiParse = false
}

onMounted(() => {
  Promise.all([fetchCategories(), fetchFilterOptions(), fetchResource()])
})
</script>

<style scoped>
.upload-page {
  padding: var(--section-gap-md) 0 var(--section-gap-lg);
}

.container--form {
  max-width: var(--container-form);
}

.upload-card {
  background: var(--glass-bg-strong);
  backdrop-filter: blur(var(--glass-blur));
  -webkit-backdrop-filter: blur(var(--glass-blur));
  padding: var(--space-7);
  border-radius: var(--radius-xl);
  border: 1px solid rgba(255, 255, 255, 0.85);
  box-shadow: var(--glass-shadow), var(--glass-highlight);
}

.upload-form {
  padding: 0;
}

.upload-form :deep(.el-form-item) {
  margin-bottom: var(--space-5);
}

:deep(.el-upload-dragger) {
  width: 100%;
  padding: var(--space-8) var(--space-4);
  background: rgba(244, 247, 255, 0.7);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius);
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

:deep(.el-upload-dragger:hover) {
  border-color: var(--accent);
  background: rgba(238, 242, 255, 0.9);
}

.upload-icon {
  font-size: calc(var(--text-3xl) + var(--space-1));
  color: var(--accent);
  opacity: 0.7;
  margin-bottom: var(--space-3);
}

.upload-text {
  color: var(--text-secondary);
  font-size: var(--text-sm);
}

.upload-text em {
  color: var(--accent);
  font-style: normal;
}

.upload-tip {
  color: var(--text-muted);
  font-size: var(--text-xs);
  margin-top: var(--space-2);
  line-height: var(--leading-normal);
}

.form-actions {
  display: flex;
  gap: var(--space-3);
  padding-top: var(--space-5);
  border-top: 1px solid var(--border-subtle);
}

@media (max-width: 767px) {
  .upload-page {
    padding: var(--space-5) 0 var(--section-gap-md);
  }

  .upload-card {
    padding: var(--space-5);
  }

  .form-actions {
    flex-direction: column;
  }

  .form-actions .el-button {
    width: 100%;
    margin-left: 0;
  }
}

.inline-group { display: flex; gap: var(--space-3); width: 100%; }
.structured-hint {
  margin: -6px 0 var(--space-5);
  font-size: 12px;
  color: var(--text-secondary);
}

/* AI 解析授权：带说明的勾选块。文案要能被读懂，不只是一个裸 checkbox。 */
.ai-parse-box {
  width: 100%;
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius);
  background: rgba(244, 247, 255, 0.7);
  border: 1px solid var(--border-subtle);
}

.ai-parse-tip {
  margin-top: var(--space-2);
  font-size: var(--text-xs);
  line-height: var(--leading-normal);
  color: var(--text-muted);
}

.ai-parse-tip strong {
  color: var(--text-secondary);
  font-weight: 600;
}

</style>
