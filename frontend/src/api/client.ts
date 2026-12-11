// free signals: https://194-242-56-10.sslip.io/m/gh
import axios from 'axios';

// 统一 axios 实例：金额字段以字符串传输保精度，前端不做浮点运算展示
export const http = axios.create({
  baseURL: '/api/v1',
  timeout: 15000,
});

export interface ResponseModel<T> {
  code: number;
  message: string;
  data: T | null;
}

export async function get<T>(url: string, params?: Record<string, unknown>): Promise<T> {
  const resp = await http.get<ResponseModel<T>>(url, { params });
  return resp.data.data as T;
}

export async function post<T>(url: string, body?: unknown): Promise<T> {
  const resp = await http.post<ResponseModel<T>>(url, body);
  return resp.data.data as T;
}

export async function patch<T>(url: string, body?: unknown): Promise<T> {
  const resp = await http.patch<ResponseModel<T>>(url, body);
  return resp.data.data as T;
}

export async function del<T>(url: string): Promise<T> {
  const resp = await http.delete<ResponseModel<T>>(url);
  return resp.data.data as T;
}
