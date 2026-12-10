<template>
  <div class="admin-layout">
    <div class="admin-container">
      <aside class="admin-sidebar">
        <div class="sidebar-header">
          <span class="sidebar-title">管理后台</span>
        </div>
        <el-menu
          :default-active="activeMenu"
          class="admin-menu"
          @select="handleSelect"
        >
          <el-menu-item index="/admin/dashboard" title="数据统计">
            <el-icon><DataAnalysis /></el-icon>
            <span>数据统计</span>
          </el-menu-item>
          <el-menu-item index="/admin/audit" title="资料审核">
            <el-icon><DocumentChecked /></el-icon>
            <span>资料审核</span>
          </el-menu-item>
          <el-menu-item index="/admin/users" title="用户管理">
            <el-icon><User /></el-icon>
            <span>用户管理</span>
          </el-menu-item>
          <el-menu-item index="/admin/banners" title="轮播配置">
            <el-icon><Picture /></el-icon>
            <span>轮播配置</span>
          </el-menu-item>
          <el-menu-item index="/admin/cards" title="卡片管理">
            <el-icon><Postcard /></el-icon>
            <span>卡片管理</span>
          </el-menu-item>
        </el-menu>
      </aside>
      <main class="admin-content">
        <router-view />
      </main>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

const activeMenu = computed(() => route.path)

const handleSelect = (index) => {
  router.push(index)
}
</script>

<style scoped>
.admin-layout {
  min-height: calc(100vh - var(--header-height));
  background: transparent;
}

.admin-container {
  display: flex;
  align-items: flex-start;
  max-width: var(--container-wide);
  margin: 0 auto;
  min-height: calc(100vh - var(--header-height));
  gap: var(--space-6);
  padding: var(--space-6);
}

.admin-sidebar {
  position: sticky;
  top: calc(var(--header-height) + var(--space-6));
  width: var(--sidebar-width);
  flex-shrink: 0;
  background: var(--glass-bg-strong);
  backdrop-filter: blur(var(--glass-blur));
  -webkit-backdrop-filter: blur(var(--glass-blur));
  border: 1px solid rgba(255, 255, 255, 0.8);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--glass-shadow), var(--glass-highlight);
}

.sidebar-header {
  display: flex;
  align-items: center;
  height: 56px;
  padding: 0 var(--space-5);
  border-bottom: 1px solid var(--border-subtle);
}

.sidebar-title {
  font-size: var(--text-sm);
  font-weight: var(--font-semibold);
  color: var(--text-primary);
  letter-spacing: 0.04em;
  white-space: nowrap;
}

.admin-menu {
  border-right: none;
  background: transparent;
  padding: var(--space-2);
}

.admin-menu .el-menu-item {
  height: var(--control-height-lg);
  line-height: var(--control-height-lg);
  color: var(--text-secondary);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  border-radius: var(--radius-sm);
  margin-bottom: var(--space-1);
  transition: var(--transition-fast);
}

.admin-menu .el-menu-item:hover {
  color: var(--text-primary);
  background: rgba(255, 255, 255, 0.9);
}

.admin-menu .el-menu-item.is-active {
  background: rgba(74, 107, 255, 0.1);
  color: var(--accent);
  font-weight: var(--font-semibold);
  box-shadow: inset 0 0 0 1px rgba(74, 107, 255, 0.14);
}

.admin-content {
  flex: 1;
  min-width: 0;
  padding: 0;
  overflow-x: auto;
}

@media (max-width: 991px) {
  .admin-container {
    gap: var(--space-4);
    padding: var(--space-4);
  }

  .admin-sidebar {
    width: 64px;
  }

  .sidebar-header {
    justify-content: center;
    padding: 0;
  }

  .sidebar-title {
    display: none;
  }

  .admin-menu {
    padding: var(--space-1);
  }

  .admin-menu :deep(.el-menu-item) {
    justify-content: center;
    padding: 0 !important;
  }

  .admin-menu :deep(.el-menu-item span) {
    display: none;
  }
}

@media (max-width: 767px) {
  .admin-container {
    flex-direction: column;
    padding: var(--space-3) var(--space-3) var(--space-5);
  }

  .admin-sidebar {
    position: static;
    width: 100%;
  }

  .admin-menu {
    display: flex;
    overflow-x: auto;
  }

  .admin-menu .el-menu-item {
    flex: 1;
    justify-content: center;
    margin-bottom: 0;
    white-space: nowrap;
  }

  .admin-menu :deep(.el-menu-item span) {
    display: inline;
  }

  .admin-content {
    width: 100%;
  }
}
</style>
