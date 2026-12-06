import axios from 'axios';
import { Capacitor } from '@capacitor/core';

// Single axios instance for the whole app: attaches the bearer token to every
// request, and — only when a session actually existed (a token was present) —
// clears storage and redirects on 401, instead of every page re-implementing
// (or forgetting to implement) this. A 401 with no prior token (e.g. a wrong
// password on the login form) is left alone so the caller's own error UI runs.
const api = axios.create({
    baseURL: Capacitor.isNativePlatform() ? 'https://storage.kawamonn.com' : undefined,
});

api.interceptors.request.use((config) => {
    const token = localStorage.getItem('token');
    if (token) {
        config.headers = config.headers ?? {};
        config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
});

api.interceptors.response.use(
    (response) => response,
    (error) => {
        const hadSession = !!localStorage.getItem('token');
        const reqUrl = axios.isAxiosError(error) ? (error.config?.url ?? '') : '';
        if (axios.isAxiosError(error) && error.response?.status === 401 && hadSession && !reqUrl.includes('/auth/')) {
            const wasAdmin = localStorage.getItem('role') === 'admin';
            localStorage.clear();
            window.location.href = wasAdmin ? '/admin/login' : '/login';
        }
        return Promise.reject(error);
    }
);

export default api;

// Shared by every page's catch blocks: pulls the backend's error message out
// of an axios error (falling back to a page-specific default) without each
// call site needing its own `any`-typed access into the error shape.
export function getErrorMessage(err: unknown, fallback: string): string {
    if (axios.isAxiosError(err)) {
        const message = (err.response?.data as { message?: string } | undefined)?.message;
        if (message) return message;
    }
    return fallback;
}
