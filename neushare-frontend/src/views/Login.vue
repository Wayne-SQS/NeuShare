<template>
  <div class="auth-page">
    <aside class="auth-aside">
      <span class="auth-blob auth-blob--1"></span>
      <span class="auth-blob auth-blob--2"></span>
      <span class="auth-blob auth-blob--3"></span>
      <div class="auth-aside__inner">
        <div class="auth-brand">
          <div class="auth-brand__mark">
            <el-icon :size="18"><Reading /></el-icon>
          </div>
          <span class="auth-brand__text">NeuShare</span>
        </div>
        <h1 class="auth-title">校园资料<br>共享平台</h1>
        <p class="auth-desc">发现、分享、交流，让每一次复习都有据可依。</p>
        <ul class="auth-points">
          <li>覆盖各年级各学期课程资料</li>
          <li>分类检索，快速定位所需内容</li>
          <li>评论、收藏，与同学一起完善笔记</li>
        </ul>
      </div>
    </aside>

    <main class="auth-main">
      <div class="auth-card">
        <h2 class="auth-card__title">欢迎回来</h2>
        <p class="auth-card__subtitle">请输入您的账号信息</p>

        <el-form
          ref="loginFormRef"
          :model="loginForm"
          :rules="loginRules"
          class="auth-form"
          label-position="top"
          @submit.prevent="handleLogin"
        >
          <el-form-item prop="username">
            <el-input
              v-model="loginForm.username"
              placeholder="请输入学号"
              prefix-icon="User"
            />
          </el-form-item>

          <el-form-item prop="password">
            <el-input
              v-model="loginForm.password"
              type="password"
              placeholder="请输入密码"
              prefix-icon="Lock"
              show-password
            />
          </el-form-item>

          <el-form-item>
            <el-checkbox v-model="rememberMe">记住我</el-checkbox>
          </el-form-item>

          <el-form-item>
            <el-button
              type="primary"
              size="large"
              :loading="loading"
              class="auth-submit"
              @click="handleLogin"
            >
              登录
            </el-button>
          </el-form-item>
        </el-form>

        <div class="auth-footer">
          <span>还没有账号？</span>
          <router-link to="/register">立即注册</router-link>
        </div>
      </div>
    </main>
  </div>
</template>

<script setup>
import { ref, reactive } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useUserStore } from '@/store/modules/user'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()

const loginFormRef = ref(null)
const loading = ref(false)
const rememberMe = ref(false)

const loginForm = reactive({
  username: '',
  password: ''
})

const loginRules = {
  username: [
    { required: true, message: '请输入学号', trigger: 'blur' }
  ],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 6, message: '密码长度至少6位', trigger: 'blur' }
  ]
}

const handleLogin = async () => {
  const valid = await loginFormRef.value.validate().catch(() => false)
  if (!valid) return

  loading.value = true
  try {
    await userStore.login(loginForm)
    ElMessage.success('登录成功')
    const redirect = route.query.redirect || '/'
    router.push(redirect)
  } catch (error) {
    console.error('Login failed:', error)
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.auth-page {
  min-height: calc(100vh - var(--header-height));
  display: flex;
  background: transparent;
}

.auth-aside {
  position: relative;
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-10) var(--space-8);
  overflow: hidden;
  color: #fff;
  background:
    radial-gradient(700px 500px at 20% 10%, rgba(124, 92, 255, 0.55), transparent 60%),
    radial-gradient(600px 480px at 90% 90%, rgba(0, 194, 203, 0.4), transparent 62%),
    linear-gradient(150deg, #1b2453 0%, #2a3a86 45%, #3358c9 100%);
}

.auth-blob {
  position: absolute;
  border-radius: 50%;
  filter: blur(36px);
  pointer-events: none;
}

.auth-blob--1 {
  width: 260px;
  height: 260px;
  top: -80px;
  right: -60px;
  background: rgba(255, 255, 255, 0.1);
}

.auth-blob--2 {
  width: 180px;
  height: 180px;
  bottom: 40px;
  left: -60px;
  background: rgba(0, 238, 255, 0.14);
}

.auth-blob--3 {
  width: 90px;
  height: 90px;
  bottom: 120px;
  right: 90px;
  background: rgba(255, 143, 177, 0.18);
}

.auth-aside__inner {
  position: relative;
  z-index: 1;
  max-width: 380px;
}

.auth-brand {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-bottom: var(--space-8);
}

.auth-brand__mark {
  width: 34px;
  height: 34px;
  border-radius: 11px;
  background: rgba(255, 255, 255, 0.18);
  border: 1px solid rgba(255, 255, 255, 0.32);
  backdrop-filter: blur(10px);
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
}

.auth-brand__text {
  font-size: var(--text-lg);
  font-weight: var(--font-bold);
  color: #ffffff;
  letter-spacing: -0.03em;
}

.auth-title {
  font-size: var(--text-display);
  font-weight: var(--font-bold);
  color: #ffffff;
  margin-bottom: var(--space-4);
  line-height: 1.2;
  letter-spacing: -0.03em;
}

.auth-desc {
  font-size: var(--text-base);
  color: rgba(255, 255, 255, 0.78);
  line-height: var(--leading-relaxed);
  margin-bottom: var(--space-7);
}

.auth-points {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.auth-points li {
  position: relative;
  padding-left: var(--space-5);
  font-size: var(--text-sm);
  color: rgba(255, 255, 255, 0.82);
}

.auth-points li::before {
  content: '';
  position: absolute;
  left: 0;
  top: 50%;
  width: 7px;
  height: 7px;
  margin-top: -3.5px;
  border-radius: 50%;
  background: #7ce8ee;
  box-shadow: 0 0 0 4px rgba(124, 232, 238, 0.16);
}

.auth-main {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-10) var(--space-8);
  background: transparent;
}

.auth-card {
  width: 100%;
  max-width: 400px;
  padding: var(--space-8);
  background: var(--glass-bg-strong);
  backdrop-filter: blur(var(--glass-blur));
  -webkit-backdrop-filter: blur(var(--glass-blur));
  border: 1px solid rgba(255, 255, 255, 0.85);
  border-radius: var(--radius-xl);
  box-shadow: 0 24px 64px rgba(41, 58, 130, 0.12), var(--glass-highlight);
}

.auth-card__title {
  font-size: var(--heading-2);
  font-weight: var(--font-bold);
  color: var(--text-primary);
  margin-bottom: var(--space-1);
}

.auth-card__subtitle {
  color: var(--text-secondary);
  font-size: var(--text-sm);
  margin-bottom: var(--space-7);
}

.auth-form {
  display: flex;
  flex-direction: column;
}

.auth-form :deep(.el-form-item) {
  margin-bottom: var(--space-5);
}

.auth-submit {
  width: 100%;
  font-weight: var(--font-semibold);
}

.auth-footer {
  text-align: center;
  margin-top: var(--space-5);
  color: var(--text-secondary);
  font-size: var(--text-sm);
}

.auth-footer a {
  color: var(--accent);
  margin-left: var(--space-1);
  font-weight: var(--font-medium);
}

.auth-footer a:hover {
  color: var(--accent-dim);
}

@media (max-width: 900px) {
  .auth-aside {
    padding: var(--space-8) var(--space-6);
  }

  .auth-title {
    font-size: var(--text-3xl);
  }
}

@media (max-width: 767px) {
  .auth-page {
    min-height: calc(100vh - var(--header-height));
  }

  .auth-aside {
    display: none;
  }

  .auth-main {
    padding: var(--space-8) var(--space-4);
    align-items: flex-start;
  }
}
</style>
