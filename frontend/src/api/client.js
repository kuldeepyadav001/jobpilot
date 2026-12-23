import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 30000,
})
export const fetchCookieHealth = () => api.get('/settings/cookie-health').then(r => r.data)
export const fetchAppSettings = () => api.get('/settings/app').then(r => r.data)
export const fetchJobs = (params) => api.get('/jobs', { params }).then(r => r.data)
export const fetchApplications = () => api.get('/applications').then(r => r.data)
export const updateAppStatus = (id, status) => api.patch(`/applications/${id}/status`, { status }).then(r => r.data)
export const updateAppNotes = (id, notes) => api.patch(`/applications/${id}/notes`, { notes }).then(r => r.data)
export const fetchResumes = () => api.get('/resumes').then(r => r.data)
export const uploadResume = (formData) => api.post('/resumes', formData, { headers: { 'Content-Type': 'multipart/form-data' } }).then(r => r.data)
export const deleteResume = (id) => api.delete(`/resumes/${id}`)
export const fetchDashboard = () => api.get('/analytics/dashboard').then(r => r.data)
export const fetchSnapshots = () => api.get('/analytics/snapshots').then(r => r.data)
export const fetchSystemHealth = () => api.get('/system/health').then(r => r.data)

export const runScraperDiagnostics = (params = {}) => api.post('/scrapers/diagnostics', null, { params }).then(r => r.data)
export const fetchScraperDiagnosticsStatus = () => api.get('/scrapers/diagnostics/status').then(r => r.data)
export const checkSession = (portal) => api.get('/scrapers/session-check', { params: { portal } }).then(r => r.data)
export const runJobCleanup = () => api.delete('/jobs/cleanup').then(r => r.data)
export const fetchResponses = () => api.get('/responses').then(r => r.data)
export const triggerEmailScan = () => api.post('/responses/scan').then(r => r.data)
// Pipeline now runs in the background; POST returns immediately, GET polls status.
export const triggerPipeline = () => api.post('/pipeline/run').then(r => r.data)
export const fetchPipelineStatus = () => api.get('/pipeline/status').then(r => r.data)
export const stopPipeline = () => api.post('/pipeline/stop').then(r => r.data)
export const fetchPipelineRuns = (params) => api.get('/pipeline/runs', { params }).then(r => r.data)
// B1: auto status scanner (reads portal status for our applications — read-only).
export const triggerStatusScan = () => api.post('/pipeline/status-scan').then(r => r.data)
export const fetchAlerts = (params) => api.get('/alerts', { params }).then(r => r.data)
export const fetchAlertCount = () => api.get('/alerts/count').then(r => r.data)
export const markAlertRead = (id) => api.post(`/alerts/${id}/read`).then(r => r.data)
export const markAllAlertsRead = () => api.post('/alerts/read-all').then(r => r.data)
// B2: screener Q&A bank (answer once, auto-fill everywhere).
export const fetchQaList = () => api.get('/qa').then(r => r.data)
export const createQa = (payload) => api.post('/qa', payload).then(r => r.data)
export const updateQa = (id, payload) => api.put(`/qa/${id}`, payload).then(r => r.data)
export const deleteQa = (id) => api.delete(`/qa/${id}`).then(r => r.data)

export default api