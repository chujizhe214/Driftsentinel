<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '../components/Icon.vue'
import { post } from '../api'
import { broadcastSessionChange, online, store } from '../store'

const route = useRoute()
const router = useRouter()
const registering = computed(() => route.query.mode === 'register')
const username = ref('')
const password = ref('')
const reveal = ref(false)
const busy = ref(false)
const error = ref('')
const hovered = ref(false)
const openedByButton = ref(false)
const formFocused = ref(false)
const expanded = computed(
  () => hovered.value || openedByButton.value || formFocused.value || busy.value,
)
const usernameInput = ref<HTMLInputElement>()
const light = ref<HTMLElement>()
const followsPointer = window.matchMedia(
  '(pointer: fine) and (prefers-reduced-motion: no-preference)',
)

function updateHover(event: PointerEvent) {
  if (event.pointerType === 'mouse') hovered.value = event.type === 'pointerenter'
}

function toggleForm() {
  openedByButton.value = !expanded.value
  hovered.value = false
}

function updateFormFocus(event: FocusEvent) {
  const content = event.currentTarget as HTMLElement
  formFocused.value = event.relatedTarget instanceof Node && content.contains(event.relatedTarget)
}

function moveLight(event: PointerEvent) {
  if (event.pointerType !== 'mouse' || !followsPointer.matches) return
  light.value?.style.setProperty('--light-x', `${(event.clientX / window.innerWidth - 0.5) * 96}px`)
  light.value?.style.setProperty(
    '--light-y',
    `${(event.clientY / window.innerHeight - 0.5) * 32}px`,
  )
}

function resetLight() {
  light.value?.style.removeProperty('--light-x')
  light.value?.style.removeProperty('--light-y')
}

const destination = computed(() => {
  const next = route.query.next
  if (typeof next !== 'string' || !next.startsWith('/') || next.startsWith('//')) return '/'
  const path = router.resolve(next).path
  return ['/', '/datasets', '/rules', '/models', '/history', '/settings'].includes(path)
    ? next
    : '/'
})

watch(
  () => store.session,
  (session) => {
    if (session?.account) void router.replace(destination.value)
  },
  { immediate: true },
)

watch(registering, () => {
  password.value = ''
  reveal.value = false
  error.value = ''
})

async function submit() {
  busy.value = true
  error.value = ''
  try {
    await post(registering.value ? '/auth/register' : '/auth/login', {
      username: username.value.trim(),
      password: password.value,
    })
    broadcastSessionChange()
    await router.replace(destination.value)
    window.location.reload()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '请求失败，请稍后重试'
    if (!hovered.value && !formFocused.value) openedByButton.value = true
    busy.value = false
    await nextTick()
    usernameInput.value?.focus()
  }
}
</script>

<template>
  <main class="auth-page" @pointermove="moveLight" @pointerleave="resetLight">
    <div ref="light" class="auth-light" aria-hidden="true"></div>
    <RouterLink to="/" class="brand auth-brand" aria-label="DriftSentinel 工作台">
      <span class="brand-icon"><Icon name="radar" :size="24" /></span>
      <strong>DriftSentinel</strong>
    </RouterLink>
    <section
      class="auth-panel"
      :class="{ expanded }"
      aria-labelledby="auth-title"
      @pointerenter="updateHover"
      @pointerleave="updateHover"
    >
      <h1 id="auth-title" class="auth-title">
        <button
          type="button"
          class="auth-toggle"
          :aria-expanded="expanded"
          aria-controls="auth-form-content"
          :aria-label="registering ? '创建账号' : '登录工作台'"
          :disabled="busy"
          @click="toggleForm"
        >
          <span class="auth-toggle-closed" aria-hidden="true">
            <Icon name="login" :size="22" />
            {{ registering ? 'SIGN UP' : 'LOGIN' }}
          </span>
          <span class="auth-toggle-open" aria-hidden="true">
            {{ registering ? '创建账号' : '登录工作台' }}
            <Icon name="chevron" :size="19" />
          </span>
        </button>
      </h1>
      <div
        id="auth-form-content"
        class="auth-disclosure"
        :inert="!expanded"
        :aria-hidden="!expanded"
      >
        <div class="auth-disclosure-clip">
          <div
            v-if="online"
            class="auth-content"
            @focusin="formFocused = true"
            @focusout="updateFormFocus"
          >
            <p>
              {{
                registering
                  ? '注册后即可导入自己的数据并保存实验。'
                  : '登录后继续使用你的数据、实验和监控规则。'
              }}
            </p>
            <form class="auth-form" @submit.prevent="submit">
              <div class="auth-field">
                <label for="account-name">用户名</label>
                <input
                  id="account-name"
                  ref="usernameInput"
                  v-model="username"
                  autocomplete="username"
                  autocapitalize="none"
                  spellcheck="false"
                  maxlength="32"
                  required
                  :disabled="busy"
                  :pattern="registering ? '[A-Za-z0-9_]{3,32}' : undefined"
                  :aria-describedby="registering ? 'username-hint' : undefined"
                />
                <small v-if="registering" id="username-hint">3–32 位字母、数字或下划线。</small>
              </div>
              <div class="auth-field">
                <label for="account-password">密码</label>
                <div class="auth-password">
                  <input
                    id="account-password"
                    v-model="password"
                    :type="reveal ? 'text' : 'password'"
                    :autocomplete="registering ? 'new-password' : 'current-password'"
                    required
                    maxlength="128"
                    :minlength="registering ? 10 : undefined"
                    :disabled="busy"
                    :aria-describedby="registering ? 'password-hint' : undefined"
                  />
                  <button
                    type="button"
                    class="icon-btn"
                    :aria-label="reveal ? '隐藏密码' : '显示密码'"
                    @click="reveal = !reveal"
                  >
                    <Icon :name="reveal ? 'eye-off' : 'eye'" />
                  </button>
                </div>
                <small v-if="registering" id="password-hint">至少 10 个字符。</small>
              </div>
              <p v-if="error" class="error-box" role="alert">{{ error }}</p>
              <button class="btn primary auth-submit" :disabled="busy">
                {{ busy ? '正在提交…' : registering ? '注册并登录' : '登录' }}
                <Icon :name="busy ? 'loader' : 'arrow'" :class="{ spin: busy }" />
              </button>
            </form>
            <p class="auth-switch">
              {{ registering ? '已有账号？' : '还没有账号？' }}
              <RouterLink
                class="link-button"
                :aria-disabled="busy"
                :to="{
                  path: '/login',
                  query: { next: route.query.next, mode: registering ? undefined : 'register' },
                }"
                @click="busy && $event.preventDefault()"
              >
                {{ registering ? '登录' : '创建账号' }}
              </RouterLink>
            </p>
            <RouterLink
              to="/"
              class="auth-demo link-button"
              :aria-disabled="busy"
              @click="busy && $event.preventDefault()"
            >
              <Icon name="back" :size="14" />
              返回示例工作台
            </RouterLink>
          </div>
          <div
            v-else
            class="auth-content local-auth"
            @focusin="formFocused = true"
            @focusout="updateFormFocus"
          >
            <p>当前是本地工作区。用在线模式启动后，就可以在此页面注册或登录。</p>
            <code>.\start.ps1 -Online</code>
            <RouterLink to="/" class="auth-demo link-button">
              <Icon name="back" :size="14" />
              返回本地工作台
            </RouterLink>
          </div>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
@property --auth-border-angle {
  syntax: '<angle>';
  inherits: false;
  initial-value: 32deg;
}

.auth-page {
  position: relative;
  isolation: isolate;
  overflow: clip;
  min-height: 100dvh;
  display: grid;
  grid-template-rows: 1fr auto 1fr;
  justify-items: center;
  padding: 42px 22px;
  background: radial-gradient(ellipse at 48% 98%, #160d26 0%, transparent 64%), #07060b;
}
.auth-light {
  position: absolute;
  z-index: -1;
  inset: -7% -10% 0;
  pointer-events: none;
  background: radial-gradient(ellipse 37% 29% at 52% 3%, #6c48ad71, transparent 100%);
  transform: translate(var(--light-x, 0px), var(--light-y, 0px));
  transition: transform 360ms ease-out;
}
.auth-light::before,
.auth-light::after {
  content: '';
  position: absolute;
  inset: 0;
  transform-origin: 52% 0;
  mask-image: linear-gradient(#000 3%, #0009 37%, transparent 85%);
}
.auth-light::before {
  background: conic-gradient(
    from 104deg at 52% 0%,
    transparent 0deg 9deg,
    #9b7be457 17deg,
    transparent 27deg,
    #bcb1e83d 35deg,
    #8965de66 39deg,
    transparent 46deg,
    #8f65e769 56deg,
    transparent 69deg,
    #c6c0e969 76deg,
    #d6c6ff87 81deg,
    transparent 89deg,
    #926bf05c 99deg,
    transparent 111deg,
    #9f86da51 122deg,
    transparent 139deg 360deg
  );
  filter: blur(14px);
  animation: sweep-light 13s ease-in-out infinite alternate;
}
.auth-light::after {
  background:
    radial-gradient(ellipse 20% 15% at 52% 2%, #e3d8ffbd, #b194ff51 43%, transparent 100%),
    conic-gradient(
      from 125deg at 52% 0%,
      transparent 0deg 10deg,
      #d7caff2e 17deg,
      transparent 23deg 38deg,
      #e3dcff38 43deg,
      transparent 47deg 58deg,
      #d8cbf951 64deg,
      transparent 71deg 87deg,
      #a97ef545 90deg,
      transparent 101deg 360deg
    );
  filter: blur(5px);
  animation: sweep-light 18s -6s ease-in-out infinite alternate-reverse;
}
@keyframes sweep-light {
  from {
    transform: rotate(-5deg);
    opacity: 0.7;
  }
  to {
    transform: rotate(6deg);
    opacity: 1;
  }
}
.auth-brand {
  align-self: end;
  margin: 0 0 22px;
  padding: 0;
  border: 0;
  gap: 11px;
}
.auth-brand strong {
  font-size: 18px;
  color: #f1edf8;
}
.auth-brand .brand-icon {
  width: 36px;
  height: 36px;
  color: #e0cffd;
  background: #171223;
  border-color: #9780b878;
  box-shadow: 0 0 22px #ae7cfa32;
}
.auth-panel {
  --auth-panel-padding: clamp(23px, 6vw, 36px);
  --auth-expand-duration: 780ms;
  --auth-expand-easing: cubic-bezier(0.44, 0, 0.23, 1);
  width: min(100%, 356px);
  min-width: 0;
  border: 1px solid transparent;
  border-radius: 20px;
  background:
    linear-gradient(156deg, #1a1524, #100e17 50%, #121019) padding-box,
    conic-gradient(
        from var(--auth-border-angle, 32deg),
        #383043 0deg 64deg,
        #79519e 91deg,
        #c99bff 113deg,
        #574266 137deg,
        #383043 160deg 246deg,
        #84778f 272deg,
        #e3e0ec 292deg,
        #666071 317deg,
        #383043 342deg 360deg
      )
      border-box;
  box-shadow:
    0 22px 60px #020106b3,
    0 0 42px #a465f118;
  animation: rotate-border 9s linear infinite;
  transition: width var(--auth-expand-duration) var(--auth-expand-easing);
}
.auth-panel.expanded {
  width: min(100%, 428px);
}
@keyframes rotate-border {
  to {
    --auth-border-angle: 392deg;
  }
}
.auth-title {
  color: #f5f1fb;
  font-size: 27px;
  font-weight: 650;
}
.auth-toggle {
  display: grid;
  width: 100%;
  padding: 23px var(--auth-panel-padding);
  border: 0;
  border-radius: 19px;
  background: transparent;
  color: inherit;
  text-align: left;
  transition: padding-bottom var(--auth-expand-duration) var(--auth-expand-easing);
}
.auth-toggle-closed,
.auth-toggle-open {
  grid-area: 1 / 1;
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 56px;
  transition:
    opacity 260ms ease,
    transform var(--auth-expand-duration) var(--auth-expand-easing);
}
.auth-toggle-closed {
  justify-content: center;
  border: 1px solid #423750;
  border-radius: 10px;
  background: linear-gradient(165deg, #21192e, #110e18);
  box-shadow:
    inset 0 4px 12px #08060d99,
    0 1px 0 #d5c7e841;
  font-size: 17px;
  font-weight: 700;
  letter-spacing: 0.28em;
}
.auth-toggle-closed svg {
  color: #dcc6ff;
}
.auth-toggle-open {
  justify-content: space-between;
  opacity: 0;
  transform: translateY(8px);
}
.auth-toggle-open svg {
  color: #cab8e3;
  transform: rotate(180deg);
}
.auth-panel.expanded .auth-toggle {
  padding-bottom: 0;
}
.auth-panel.expanded .auth-toggle-closed {
  opacity: 0;
  transform: translateY(-8px) scale(0.98);
}
.auth-panel.expanded .auth-toggle-open {
  opacity: 1;
  transform: translateY(0);
  transition-delay: 140ms, 0ms;
}
.auth-disclosure {
  display: grid;
  grid-template-rows: 0fr;
  opacity: 0;
  visibility: hidden;
  transition:
    grid-template-rows var(--auth-expand-duration) var(--auth-expand-easing),
    opacity 300ms ease,
    visibility 0ms linear var(--auth-expand-duration);
}
.auth-panel.expanded .auth-disclosure {
  grid-template-rows: 1fr;
  opacity: 1;
  visibility: visible;
  transition-delay: 0ms, 160ms, 0ms;
}
.auth-disclosure-clip {
  min-height: 0;
  overflow: hidden;
}
.auth-content {
  padding: 0 var(--auth-panel-padding) var(--auth-panel-padding);
}
.local-auth {
  display: grid;
  gap: 18px;
}
.auth-content > p:first-child,
.auth-switch,
.auth-field small {
  color: #b5abca;
}
.auth-form {
  display: grid;
  gap: 16px;
  margin-top: 24px;
}
.auth-field {
  display: grid;
  gap: 7px;
  color: #e2dceb;
}
.auth-field input {
  display: block;
  width: 100%;
  min-height: 46px;
  padding: 9px 12px;
  border: 1px solid #51475f;
  border-radius: 9px;
  background: #0c0a14;
  color: #f5f1fb;
  caret-color: #d6a9ff;
}
.auth-page :focus-visible {
  outline: 2px solid #d5b2ff;
  outline-offset: 3px;
}
.auth-password {
  position: relative;
}
.auth-password input {
  padding-right: 44px;
}
.auth-password button {
  position: absolute;
  inset: 50% 5px auto auto;
  transform: translateY(-50%);
  width: 35px;
  height: 35px;
  color: #b5abca;
}
.btn.auth-submit {
  min-height: 46px;
  border-radius: 9px;
  border-color: #ebe1fa;
  background: linear-gradient(105deg, #e9e5ef 5%, #e5d3f9 52%, #d5b4f3 100%);
  color: #201329;
  font-weight: 650;
}
.btn.auth-submit:hover {
  border-color: #f4e8ff;
  background: linear-gradient(105deg, #fbf7ff 5%, #ecdefe 52%, #e4ccfd 100%);
}
.auth-switch {
  margin: 19px 0;
  text-align: center;
}
.auth-switch .link-button {
  margin-left: 4px;
  color: #dec4fc;
}
.auth-demo {
  display: flex;
  justify-content: center;
  gap: 6px;
  padding-top: 16px;
  border-top: 1px solid #30283d;
  color: #c7bfd3;
}
@media (max-width: 480px) {
  .auth-light {
    inset-inline: -40%;
  }
  .auth-field input {
    font-size: 16px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .auth-light {
    transform: none;
    transition: none;
  }
  .auth-light::before,
  .auth-light::after,
  .auth-panel {
    animation: none;
  }
}
</style>
