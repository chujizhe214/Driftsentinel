import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import App from './App.vue'
import './style.css'

if (location.pathname === '/login' || location.pathname === '/login/') {
  history.replaceState(history.state, '', `/#/login${location.search}`)
}

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', component: () => import('./pages/Workbench.vue'), meta: { title: '实验工作台' } },
    { path: '/datasets', component: () => import('./pages/Datasets.vue'), meta: { title: '数据集' } },
    { path: '/models', component: () => import('./pages/Models.vue'), meta: { title: '模型' } },
    { path: '/history', component: () => import('./pages/History.vue'), meta: { title: '实验历史' } },
    { path: '/compare', component: () => import('./pages/Compare.vue'), meta: { title: '实验对比' } },
    { path: '/trends', component: () => import('./pages/Trends.vue'), meta: {title:'漂移趋势'} },
    { path: '/rules', component: () => import('./pages/Rules.vue'), meta: { title: '监控规则' } },
    { path: '/settings', component: () => import('./pages/Settings.vue'), meta: { title: '设置' } },
    { path: '/login', component: () => import('./pages/Login.vue'), meta: { title: '登录工作台' } },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
createApp(App).use(router).mount('#app')
