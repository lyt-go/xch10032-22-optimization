import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import HydrologyDashboard from '@/views/HydrologyDashboard.vue'
import DrillSettlementView from '@/views/DrillSettlementView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/dashboard', name: 'dashboard', component: HydrologyDashboard },
    { path: '/drill-settlement', name: 'drill-settlement', component: DrillSettlementView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
