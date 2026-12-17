<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from './components/Icon.vue'
import { post } from './api'
import {
  broadcastSessionChange,
  dataset,
  guest,
  initialize,
  notify,
  online,
  sessionChangeKey,
  store,
} from './store'
const route = useRoute()
const router = useRouter()
const mobile = ref(false)
const signingOut = ref(false)
const account = computed(() => store.session?.account)
const nav = [
  { path: '/', icon: 'flask', label: '实验工作台' },
  { path: '/history', icon: 'history', label: '实验历史' },
  { path: '/compare', icon: 'chart', label: '实验对比' },
  { path: '/models', icon: 'layers', label: '模型', groupStart: true },
  { path: '/datasets', icon: 'database', label: '数据集' },
  { path: '/trends', icon: 'trending-up', label: '漂移趋势', groupStart: true },
  { path: '/rules', icon: 'bell', label: '监控规则' },
]
const activeNavIndex = computed(() =>
  Math.max(
    nav.findIndex((item) => route.path === item.path),
    0,
  ),
)
const activeGroupIndex = computed(() =>
  nav.slice(0, activeNavIndex.value + 1).filter((item) => item.groupStart).length,
)
const collapsed = ref(localStorage.getItem('ds-sidebar') === 'compact')
function toggleSidebar(){
  collapsed.value = !collapsed.value
  localStorage.setItem('ds-sidebar', collapsed.value ? 'compact' : 'full')
}
function syncSession(event: StorageEvent) {
  if (online.value && event.key === sessionChangeKey) window.location.reload()
}
onMounted(() => {
  window.addEventListener('storage', syncSession)
  void initialize()
})
onUnmounted(() => window.removeEventListener('storage', syncSession))
async function signOut() {
  signingOut.value = true
  try {
    await post('/auth/logout')
    broadcastSessionChange()
    await router.replace('/')
    window.location.reload()
  } catch (cause) {
    signingOut.value = false
    notify(cause instanceof Error ? cause.message : '退出登录失败', true)
  }
}
</script>
<template>
  <RouterView v-if="route.path === '/login' && store.session" />
  <div v-else class="app-layout" :class="{'compact-nav':collapsed}">
    <aside class="sidebar" :class="{ open: mobile }">
      <RouterLink to="/" class="brand">
        <span class="brand-icon"><Icon name="radar" :size="24" /></span>
        <span>
          <strong>
            DriftSentinel
            <span class="brand-version">v1</span>
          </strong>
          <small>Model quality workbench</small>
        </span>
      </RouterLink>
      <div class="workspace-select">
        <div class="workspace-letter">{{ account?.username[0]?.toUpperCase() || 'D' }}</div>
        <div class="workspace-name">
          <small>{{ guest ? '访客模式' : online ? '个人工作区' : '本地工作区' }}</small>
          <strong :title="account?.username">
            {{ account?.username || (guest ? '示例工作区' : '我的模型实验室') }}
          </strong>
        </div>
      </div>
      <p class="nav-caption">工作空间</p>
      <nav
        class="sidebar-nav"
        aria-label="主导航"
        :style="{ '--nav-active-index': activeNavIndex, '--nav-group-index': activeGroupIndex }"
      >
        <span v-if="route.path !== '/settings'" class="nav-glider-track" aria-hidden="true">
          <span class="nav-glider"></span>
        </span>
        <RouterLink
          v-for="item in nav"
          :key="item.path"
          :title="item.label"
          :aria-label="item.label"
          :to="item.path"
          class="nav-link"
          :class="{ active: route.path === item.path, 'group-start': item.groupStart }"
          @click="mobile = false"
        >
          <Icon :name="item.icon" />
          <span>{{ item.label }}</span>
          <span v-if="item.path === '/history' && store.experiments.length" class="nav-count">
            {{ store.experiments.length }}
          </span>
        </RouterLink>
      </nav>
      <div class="sidebar-spacer"></div>
      <RouterLink
        to="/settings" aria-label="设置" title="设置"
        class="nav-link settings-link"
        :class="{ active: route.path === '/settings' }"
        @click="mobile = false"
      >
        <Icon name="settings" />
        <span>设置</span>
      </RouterLink>
      <div v-if="!online" class="local-footer">
        <div>
          <span class="status-dot"></span>
          <strong>本地优先，安心实验</strong>
        </div>
        <small>数据与模型保存在你的设备</small>
        <span class="footer-version">DriftSentinel 1.0.0</span>
      </div>
    </aside>
    <div v-if="mobile" class="sidebar-scrim" @click="mobile = false"></div>
    <main class="main-area">
      <header class="topbar">
        <div class="breadcrumbs">
          <button class="icon-btn mobile-menu" aria-label="展开菜单" @click="mobile = !mobile">
            <Icon name="menu" />
          </button>
          <button class="icon-btn desktop-toggle" :aria-label="collapsed?'展开侧栏':'收起侧栏'" :title="collapsed?'展开侧栏':'收起侧栏'" @click="toggleSidebar"><Icon name="menu"/></button>
          <span>工作空间</span>
          <Icon name="right" :size="12" />
          <strong>{{ route.meta.title }}</strong>
        </div>
        <div class="topbar-right">
          <span class="local-badge" :class="{ 'online-badge': online }">
            <span class="status-dot" :class="{ offline: store.connectionError }"></span>
            {{ store.connectionError ? '服务未连接' : online ? '在线工作台' : '本地运行' }}
          </span>
          <RouterLink
            v-if="guest"
            :to="{ path: '/login', query: { next: route.fullPath } }"
            class="header-tool account-action"
          >
            <Icon name="login" />登录
          </RouterLink>
          <button
            v-else-if="account"
            class="header-tool account-action"
            :disabled="signingOut"
            @click="signOut"
          >
            <Icon name="logout" />退出登录
          </button>
          <RouterLink
            v-else-if="store.session?.mode === 'local'"
            to="/login"
            class="header-tool account-action"
          >
            <Icon name="login" />在线登录
          </RouterLink>
          <template v-else>
            <span class="topbar-divider"></span>
            <span class="avatar">L</span>
          </template>
        </div>
      </header>
      <div v-if="(store.loading && !store.ready) || signingOut" class="app-loading">
        <Icon name="loader" :size="26" class="spin" />
        <strong>{{ signingOut ? '正在退出登录' : '正在连接工作区' }}</strong>
      </div>
      <div v-else-if="store.connectionError" class="connection-state">
        <Icon name="cable" :size="36" />
        <h1>暂时无法连接工作区</h1>
        <p>{{ store.connectionError }}</p>
        <p v-if="store.session?.mode === 'local'" class="muted">
          请启动业务服务后重新连接：
          <code>python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000</code>
        </p>
        <button class="btn primary" @click="initialize">
          <Icon name="refresh" />
          重新连接
        </button>
      </div>
      <div v-else class="page-content">
        <section
          v-if="guest && route.path === '/'"
          class="guest-notice mb-20"
          aria-labelledby="guest-notice-title"
        >
          <span class="guest-notice-icon"><Icon name="flask" :size="20" /></span>
          <div class="guest-notice-copy">
            <strong id="guest-notice-title">当前为访客模式</strong>
            <p>可直接运行示例，实验结果暂存 1 小时。登录后可导入自己的数据并保存实验。</p>
          </div>
          <RouterLink
            :to="{ path: '/login', query: { next: route.fullPath } }"
            class="header-primary guest-notice-action"
          >
            登录工作台
            <Icon name="arrow" class="action-arrow" />
          </RouterLink>
        </section>
        <RouterView />
        <footer class="page-footer">
          <span>
            <Icon name="shield" :size="12" />
            {{ guest ? '公开示例数据' : online ? '个人工作区' : '数据仅在本地处理' }}
          </span>
          <span v-if="route.path === '/' && !route.query.tab && dataset">{{ dataset.source }} · V1.0</span>
          <span v-else>DriftSentinel · V1.0</span>
        </footer>
      </div>
    </main>
    <div class="toast-stack" aria-live="polite">
      <div v-for="t in store.toasts" :key="t.id" class="toast" :class="t.tone">
        <Icon :name="t.tone === 'error' ? 'warning' : 'success'" />
        <span>{{ t.text }}</span>
        <button
          class="icon-btn"
          aria-label="关闭提示"
          @click="store.toasts = store.toasts.filter((x) => x.id !== t.id)"
        >
          <Icon name="x" :size="13" />
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.workspace-name {
  min-width: 0;
  flex: 1;
}
.workspace-name strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.workspace-letter {
  flex-shrink: 0;
}
.account-action {
  min-height: 34px;
  gap: 6px;
}
.guest-notice {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 14px;
  padding: 14px 16px;
  border: 1px solid #5b4778;
  border-inline-start: 3px solid #be94ef;
  border-radius: var(--radius);
  background: linear-gradient(100deg, #2a1d3c, #191320 85%);
}
.guest-notice-icon {
  display: grid;
  width: 39px;
  height: 39px;
  place-items: center;
  border: 1px solid #6a5187;
  border-radius: 9px;
  background: #38264e;
  color: #ead6ff;
}
.guest-notice-copy strong {
  font-size: 14px;
  color: #f5ebff;
}
.guest-notice-copy p {
  margin-top: 2px;
  color: #d1c1e6;
}
.guest-notice-action {
  background-color: #ddc5f6;
  color: #20112d;
}
.guest-notice-action:hover:not(:disabled) {
  background-color: #eedbff;
  box-shadow: inset 0 1px 0 #ffffff60, 0 3px 18px #ddc5f624;
}
@media (max-width: 600px) {
  .online-badge {
    display: none;
  }
  .guest-notice {
    grid-template-columns: auto minmax(0, 1fr);
    align-items: start;
    gap: 10px;
    padding: 12px;
  }
  .guest-notice-action {
    grid-column: 2;
    justify-self: start;
  }
}
</style>
