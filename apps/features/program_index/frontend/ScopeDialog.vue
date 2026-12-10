<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { FolderPlus, HardDrive, X } from '@lucide/vue';
import { confirmOnEnter } from './keyboard';

const props = defineProps<{ roots: string[]; drives: string[]; saving: boolean; error: string }>();
const emit = defineEmits<{ close: []; save: [roots: string[]] }>();
const dialog = ref<HTMLDialogElement>();
const roots = ref([...props.roots]);
const path = ref('');
onMounted(() => dialog.value?.showModal());

function addPath(input: string) {
  const value = input.trim();
  if (!value) return;
  if (!roots.value.some(root => root.toLowerCase() === value.toLowerCase())) roots.value.push(value);
}

function addInput() {
  if (props.saving || !path.value.trim()) return;
  addPath(path.value);
  path.value = '';
}

function save() {
  if (props.saving) return;
  addPath(path.value);
  emit('save', [...roots.value]);
}
</script>

<template>
  <dialog ref="dialog" class="index-dialog" aria-labelledby="scope-title"
    @cancel.prevent="!saving && emit('close')">
    <div class="dialog-heading">
      <h2 id="scope-title">扫描范围</h2>
      <button type="button" class="icon-button" aria-label="关闭扫描范围" :disabled="saving" @click="emit('close')"><X :size="18" /></button>
    </div>
    <section class="scope-defaults">
      <h3>默认扫描范围</h3>
      <p>扫描开始菜单、桌面快捷方式、Windows 注册应用和 App Paths，并在系统安装目录、各固定磁盘上常见的便携软件目录中查找程序。</p>
    </section>
    <label class="field-label" for="root-path">额外扫描目录</label>
    <p class="field-hint">递归查找 EXE 和 COM 程序，跳过识别到的项目、依赖、构建缓存和重解析点。也可输入移动磁盘路径；扫描整个磁盘可能较慢。</p>
    <div class="root-input">
      <input id="root-path" v-model="path" class="index-input" placeholder="例如 D:\Tools" :disabled="saving" autocomplete="off" spellcheck="false" autofocus @keydown.enter="confirmOnEnter($event, addInput)" />
      <button type="button" class="button button-secondary" :disabled="saving || !path.trim()" @click="addInput"><FolderPlus :size="15" />添加</button>
    </div>
    <button v-if="drives.length" type="button" class="text-button drives-button" :disabled="saving"
      @click="drives.forEach(addPath)"><HardDrive :size="15" />加入所有本地固定磁盘</button>
    <ul v-if="roots.length" class="root-list">
      <li v-for="(root, idx) in roots" :key="root">
        <span dir="auto">{{ root }}</span>
        <button type="button" class="icon-button" :aria-label="'移除 ' + root" :disabled="saving" @click="roots.splice(idx, 1)"><X :size="15" /></button>
      </li>
    </ul>
    <p v-if="error" class="alert alert-error" role="alert">{{ error }}</p>
    <footer class="dialog-actions">
      <span>保存后，下次扫描生效。</span>
      <button class="button button-primary" :disabled="saving" @click="save">{{ saving ? '正在保存…' : '保存范围' }}</button>
    </footer>
  </dialog>
</template>
