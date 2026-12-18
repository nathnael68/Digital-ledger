import { apiClient } from './api';
import {
  DocumentExtractionState,
  DocumentScanSettings,
  ScannedDocumentDetail,
  ScannedDocumentListResponse,
} from '../types/documentScan';
import { SaleDetail } from '../types/sale';

export const documentScanService = {
  async getSettings(): Promise<DocumentScanSettings> {
    const res = await apiClient.get<DocumentScanSettings>('/documents/settings');
    return res.data;
  },

  async updateSettings(payload: Partial<DocumentScanSettings>): Promise<DocumentScanSettings> {
    const res = await apiClient.put<DocumentScanSettings>('/documents/settings', payload);
    return res.data;
  },

  async purgeExpiredDocuments(): Promise<{ purged_count: number; message: string }> {
    const res = await apiClient.post<{ purged_count: number; message: string }>(
      '/documents/purge-expired'
    );
    return res.data;
  },

  async uploadDocuments(
    files: File[],
    existingDocumentId?: string
  ): Promise<ScannedDocumentDetail> {
    const formData = new FormData();
    files.forEach((f) => formData.append('files', f));

    const res = await apiClient.post<ScannedDocumentDetail>('/documents/upload', formData, {
      params: existingDocumentId ? { document_id: existingDocumentId } : undefined,
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 90000,
    });
    return res.data;
  },

  async listDocuments(params?: {
    status?: string;
    drafts_only?: boolean;
    page?: number;
    page_size?: number;
  }): Promise<ScannedDocumentListResponse> {
    const res = await apiClient.get<ScannedDocumentListResponse>('/documents', { params });
    return res.data;
  },

  async getDocument(documentId: string): Promise<ScannedDocumentDetail> {
    const res = await apiClient.get<ScannedDocumentDetail>(`/documents/${documentId}`);
    return res.data;
  },

  async fetchAuthenticatedBlobUrl(relativePath: string): Promise<string> {
    const res = await apiClient.get(relativePath, {
      responseType: 'blob',
      timeout: 30000,
    });
    return URL.createObjectURL(res.data);
  },

  async transformPage(
    documentId: string,
    pageId: string,
    payload: {
      rotate_degrees?: number;
      crop_box?: { x: number; y: number; width: number; height: number };
    }
  ): Promise<ScannedDocumentDetail> {
    const res = await apiClient.post<ScannedDocumentDetail>(
      `/documents/${documentId}/pages/${pageId}/transform`,
      payload
    );
    return res.data;
  },

  async replacePage(
    documentId: string,
    pageId: string,
    file: File
  ): Promise<ScannedDocumentDetail> {
    const formData = new FormData();
    formData.append('file', file);
    const res = await apiClient.put<ScannedDocumentDetail>(
      `/documents/${documentId}/pages/${pageId}/replace`,
      formData,
      {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 45000,
      }
    );
    return res.data;
  },

  async deletePage(documentId: string, pageId: string): Promise<ScannedDocumentDetail> {
    const res = await apiClient.delete<ScannedDocumentDetail>(
      `/documents/${documentId}/pages/${pageId}`
    );
    return res.data;
  },

  async processOcr(documentId: string): Promise<ScannedDocumentDetail> {
    const res = await apiClient.post<ScannedDocumentDetail>(
      `/documents/${documentId}/process`,
      {},
      { timeout: 150000 }
    );
    return res.data;
  },

  async saveReview(
    documentId: string,
    reviewedData: DocumentExtractionState,
    saveAsDraft: boolean = false
  ): Promise<ScannedDocumentDetail> {
    const res = await apiClient.put<ScannedDocumentDetail>(`/documents/${documentId}/review`, {
      reviewed_data: reviewedData,
      save_as_draft: saveAsDraft,
    });
    return res.data;
  },

  async confirmAndCreateSale(
    documentId: string,
    reviewedData: DocumentExtractionState,
    idempotencyKey?: string
  ): Promise<SaleDetail> {
    const res = await apiClient.post<SaleDetail>(`/documents/${documentId}/confirm`, {
      reviewed_data: reviewedData,
      idempotency_key: idempotencyKey,
    });
    return res.data;
  },

  async deleteDocument(documentId: string): Promise<{ message: string }> {
    const res = await apiClient.delete<{ message: string }>(`/documents/${documentId}`);
    return res.data;
  },
};
