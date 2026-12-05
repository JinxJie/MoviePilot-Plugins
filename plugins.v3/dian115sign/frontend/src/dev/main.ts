import { createApp } from 'vue';
import AppPage from '../components/AppPage.vue';
import { createPreviewApi, previewId } from './fixtures';
createApp(AppPage, { api: createPreviewApi(), pluginId: previewId }).mount('#app');
