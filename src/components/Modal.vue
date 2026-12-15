<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, useId } from 'vue'
import Icon from './Icon.vue'
import type { ModalOrigin } from '../modalOrigin'
const props = defineProps<{ title: string; wide?: boolean; confirmation?: string; origin?: ModalOrigin }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLElement>()
const backdrop = ref<HTMLElement>()
const descriptionId = useId()
let previous: HTMLElement | undefined
let previousOverflow = ''
function keys(e: KeyboardEvent) {
  if (e.key === 'Escape') emit('close')
  if (e.key === 'Tab') {
    const els = dialog.value?.querySelectorAll<HTMLElement>(
      'button:not(:disabled),input,select,a[href],textarea',
    )
    if (!els?.length) return
    const first = els[0],
      last = els[els.length - 1]
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault()
      last?.focus()
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault()
      first?.focus()
    }
  }
}
function animateOpen(from?: ModalOrigin['bounds']) {
  const panel = dialog.value
  if (!panel || matchMedia('(prefers-reduced-motion: reduce)').matches) return

  const to = panel.getBoundingClientRect()
  const timing: KeyframeAnimationOptions = {
    duration: 300,
    easing: 'cubic-bezier(.22, 1, .36, 1)',
    fill: 'backwards',
  }
  const initial = from?.width && from.height
    ? {
        transformOrigin: 'top left',
        transform: `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width}, ${from.height / to.height})`,
      }
    : { transformOrigin: 'center', transform: 'scale(.96)' }
  panel.animate(
    [
      { ...initial, opacity: 0.45 },
      { transformOrigin: initial.transformOrigin, transform: 'none', opacity: 1 },
    ],
    timing,
  )
  backdrop.value?.animate([{ opacity: 0 }, { opacity: 1 }], timing)
}
onMounted(() => {
  previous = props.origin?.returnFocus ??
    (document.activeElement instanceof HTMLElement ? document.activeElement : undefined)
  previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  document.addEventListener('keydown', keys)
  animateOpen(props.origin?.bounds)
  const initialFocus =
    dialog.value?.querySelector<HTMLElement>('[data-modal-initial-focus]') ??
    dialog.value?.querySelector<HTMLElement>('button,input')
  initialFocus?.focus({ preventScroll: true })
})
onBeforeUnmount(() => {
  document.body.style.overflow = previousOverflow
  document.removeEventListener('keydown', keys)
  if (previous?.isConnected) previous.focus({ preventScroll: true })
})
</script>
<template>
  <Teleport to="body">
    <div ref="backdrop" class="modal-backdrop" @click.self="emit('close')">
      <section
        ref="dialog"
        class="modal"
        :class="{ wide, 'modal-confirmation': confirmation }"
        role="dialog"
        aria-modal="true"
        :aria-label="title"
        :aria-describedby="confirmation ? descriptionId : undefined"
      >
        <header class="modal-head">
          <h2>
            <span v-if="confirmation" class="modal-confirmation-icon">
              <Icon :name="confirmation" :size="17" />
            </span>
            {{ title }}
          </h2>
          <button type="button" class="icon-btn" aria-label="关闭对话框" @click="emit('close')">
            <Icon name="x" />
          </button>
        </header>
        <div :id="confirmation ? descriptionId : undefined" class="modal-body"><slot /></div>
        <footer v-if="$slots.footer" class="modal-footer"><slot name="footer" /></footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.modal-confirmation {
  width: min(420px, 100%);
}
.modal-confirmation .modal-body {
  color: var(--muted);
  line-height: 1.7;
}
.modal-confirmation .modal-head h2 {
  display: flex;
  align-items: center;
  gap: 10px;
}
.modal-confirmation-icon {
  display: grid;
  flex: none;
  place-items: center;
  width: 34px;
  height: 34px;
  border: 1px solid var(--control-line);
  border-radius: 9px;
  background: var(--raised);
  color: var(--muted);
}
</style>
