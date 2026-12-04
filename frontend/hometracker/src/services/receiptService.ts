import { storageService } from './storageService';
import { API_BASE_URL as API_ROOT } from '@/config/api';

const API_BASE_URL = `${API_ROOT}/receipts`;

const getHeaders = () => {
    const headers: HeadersInit = {
        'Content-Type': 'application/json',
    };
    const token = storageService.getToken();
    if (token) {
        headers['Authorization'] = `Bearer ${token}`;
    }
    return headers;
};

// --- TYPES DECLARED IN BACKEND ---
export type SettledStatus = 'unsettled' | 'pending' | 'settled';

export interface BackendOwner {
  id: string;
  amount: number; 
  settled: SettledStatus;
}

export interface BackendItem {
  id: string;
  name: string;
  receipt_name: string;
  size: number | null;
  size_type: 'none' | 'volume' | 'weight' | 'pcs';
  quantity: number;
  price_paid: number;
  owners: BackendOwner[];
}

export interface ReceiptModel {
  id: string;
  label: string;
  model_name: string;
  supports_multimodal: boolean;
  configured: boolean;
  is_default: boolean;
}

export interface OCREngineOption {
  id: string;
  label: string;
  is_default: boolean;
}

export interface ReceiptModelsConfig {
  models: ReceiptModel[];
  ocrEngines: OCREngineOption[];
}

export interface BackendParseMeta {
  model: string;
  multimodal: boolean;
  ocr_engine?: string | null;
  ocr_duration_ms: number | null;
  llm_duration_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  ocr_raw_text: string | null;
  validation_enabled?: boolean | null;
  validation_ran?: boolean | null;
  validation_accepted?: boolean | null;
  validation_duration_ms?: number | null;
  validation_prompt_tokens?: number | null;
  validation_completion_tokens?: number | null;
  validation_initial_diff?: number | null;
  validation_final_diff?: number | null;
  validation_notes?: string | null;
}

export interface BackendReceipt {
  id: string;
  store: { name: string };
  total_amount: number;
  payment_method: string;
  created_at: string;
  payee: string;
  parse_meta?: BackendParseMeta | null;
  items: BackendItem[];
}

export interface BackendDebtor {
  debtor: string;
  debtor_share: number;
  status: SettledStatus;
}

export interface BackendDebts {
  payee: string;
  payee_share: number;
  debtors: BackendDebtor[];
}

// --- TYPES EXPECTED BY UI ---
export interface UIOwner {
  userId: string;
  amount: number; 
  settled: SettledStatus;
}

export interface UIItem {
  id: string;
  name: string;
  qty: number;
  size: string;
  rawSize: number | null;
  price: number;
  owners: UIOwner[]; 
}

export interface UIParseMeta {
  model: string;
  shortModel: string;
  multimodal: boolean;
  ocrEngine: string | null;
  ocrDurationMs: number | null;
  llmDurationMs: number | null;
  totalDurationMs: number | null;
  promptTokens: number | null;
  completionTokens: number | null;
  ocrRawText: string | null;
  validationEnabled: boolean | null;
  validationRan: boolean | null;
  validationAccepted: boolean | null;
  validationDurationMs: number | null;
  validationPromptTokens: number | null;
  validationCompletionTokens: number | null;
  validationInitialDiff: number | null;
  validationFinalDiff: number | null;
  validationNotes: string | null;
}

export interface UploadReceiptInput {
  file: File;
  modelId: string;
  multimodal: boolean;
  validate?: boolean;
  ocrEngine?: string;
}

export interface UIReceipt {
  id: string;
  storeName: string;
  date: string;
  totalAmount: number; // Sum of items (matches debt breakdown)
  scannedTotal: number; // Total printed/scanned on the receipt
  payee: string;
  settled: boolean; // Derived from items
  parseMeta: UIParseMeta | null;
  items: UIItem[];
}

// --- TRANSFORMATION LOGIC ---
export const formatShortModelName = (model: string): string => {
  const idx = model.lastIndexOf('/');
  return idx >= 0 && idx < model.length - 1 ? model.slice(idx + 1) : model;
};

const mapParseMeta = (meta?: BackendParseMeta | null): UIParseMeta | null => {
  if (!meta) return null;
  const ocrDurationMs = meta.ocr_duration_ms ?? null;
  const llmDurationMs = meta.llm_duration_ms ?? null;
  const validationDurationMs = meta.validation_duration_ms ?? null;
  const totalDurationMs =
    llmDurationMs !== null
      ? (ocrDurationMs ?? 0) + llmDurationMs + (validationDurationMs ?? 0)
      : null;

  return {
    model: meta.model,
    shortModel: formatShortModelName(meta.model),
    multimodal: Boolean(meta.multimodal),
    ocrEngine: meta.ocr_engine ?? null,
    ocrDurationMs,
    llmDurationMs,
    totalDurationMs,
    promptTokens: meta.prompt_tokens ?? null,
    completionTokens: meta.completion_tokens ?? null,
    ocrRawText: meta.ocr_raw_text ?? null,
    validationEnabled: meta.validation_enabled ?? null,
    validationRan: meta.validation_ran ?? null,
    validationAccepted: meta.validation_accepted ?? null,
    validationDurationMs,
    validationPromptTokens: meta.validation_prompt_tokens ?? null,
    validationCompletionTokens: meta.validation_completion_tokens ?? null,
    validationInitialDiff: meta.validation_initial_diff ?? null,
    validationFinalDiff: meta.validation_final_diff ?? null,
    validationNotes: meta.validation_notes ?? null,
  };
};
const formatSize = (size: number | null, type: string): string => {
  if (size === null || type === 'none') return '-';
  
  if (type === 'weight') {
    if (size < 1) return `${(size * 1000).toFixed(0)}g`;
    return `${size}kg`;
  }
  
  if (type === 'volume') {
    if (size < 1) return `${(size * 1000).toFixed(0)}ml`;
    return `${size}L`;
  }
  
  if (type === 'pcs') return `${size} pcs`;
  
  return `${size}`;
};

const formatDate = (isoString: string): string => {
  const date = new Date(isoString);
  return `${date.getFullYear()}.${String(date.getMonth() + 1).padStart(2, '0')}.${String(date.getDate()).padStart(2, '0')}.`;
};

// --- API CALLS ---
export const receiptService = {
  fetchReceipts: async (householdId: string): Promise<UIReceipt[]> => {
    const response = await fetch(`${API_BASE_URL}/${householdId}`, {
      headers: getHeaders(),
    });
    
    if (!response.ok) throw new Error('Failed to fetch receipts');
    
    const json = await response.json();
    const rawReceipts: BackendReceipt[] = json.data;

    return rawReceipts.map(receipt => {
      const items = receipt.items.map(item => ({
        id: item.id,
        name: item.name,
        qty: item.quantity,
        size: formatSize(item.size, item.size_type),
        rawSize: item.size,
        price: Number(item.price_paid),
        owners: item.owners.map(o => ({
          userId: o.id,
          amount: Number(o.amount),
          settled: o.settled
        })),
      }));

      // A receipt is settled if all non-payee owners are settled across ALL items
      // Check every owner of every item: if user != payee, they must be settled.
      const allOwnersSettled = items.every(item => 
        item.owners.every(o => o.userId === receipt.payee || o.settled === 'settled')
      );

      const itemsTotal = Math.round(
        items.reduce((sum, item) => sum + item.qty * item.price, 0) * 100
      ) / 100;

      return {
        id: receipt.id,
        storeName: receipt.store.name,
        date: formatDate(receipt.created_at),
        totalAmount: itemsTotal,
        scannedTotal: Number(receipt.total_amount),
        payee: receipt.payee,
        settled: allOwnersSettled,
        parseMeta: mapParseMeta(receipt.parse_meta),
        items
      };
    });
  },

  fetchModelsConfig: async (): Promise<ReceiptModelsConfig> => {
    const response = await fetch(`${API_BASE_URL}/models`, {
      headers: getHeaders(),
    });
    if (!response.ok) throw new Error('Failed to fetch receipt models');
    const json = await response.json();
    return {
      models: json.data ?? [],
      ocrEngines: json.ocr_engines ?? [
        { id: 'rapidocr', label: 'RapidOCR (Neural + Layout)', is_default: true },
        { id: 'tesseract', label: 'Tesseract (Classic)', is_default: false },
      ],
    };
  },

  fetchModels: async (): Promise<ReceiptModel[]> => {
    const config = await receiptService.fetchModelsConfig();
    return config.models;
  },

  fetchReceiptDebts: async (receiptId: string): Promise<BackendDebts> => {
    const response = await fetch(`${API_BASE_URL}/${receiptId}/debts`, {
      headers: getHeaders(),
    });
    if (!response.ok) throw new Error('Failed to fetch debts');
    return await response.json();
  },

  uploadReceipt: async (
    householdId: string,
    file: File,
    options?: { modelId?: string; multimodal?: boolean; validate?: boolean; ocrEngine?: string }
  ) => {
    const formData = new FormData();
    formData.append('file', file);
    if (options?.modelId !== undefined) {
      formData.append('model_id', options.modelId);
    }
    if (options?.multimodal !== undefined) {
      formData.append('multimodal', String(options.multimodal));
    }
    if (options?.validate !== undefined) {
      formData.append('validate', String(options.validate));
    }
    if (options?.ocrEngine !== undefined) {
      formData.append('ocr_engine', options.ocrEngine);
    }

    const token = storageService.getToken();
    const response = await fetch(`${API_BASE_URL}/parse?household_id=${householdId}`, {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${token}`
      },
      body: formData,
    });

    if (!response.ok) {
      const errorData = await response.json();
      throw new Error(errorData.detail || 'Upload failed');
    }

    return await response.json();
  },

  updateItemOwners: async (receiptId: string, itemId: string, owners: UIOwner[]) => {
    const response = await fetch(`${API_BASE_URL}/${receiptId}/${itemId}`, {
      method: 'PUT',
      headers: getHeaders(),
      body: JSON.stringify({
        owners: owners.map(o => ({
          id: o.userId,
          amount: o.amount
        }))
      }),
    });

    if (!response.ok) {
      const errorData = await response.json();
      throw new Error(errorData.detail || 'Failed to update owners');
    }

    return await response.json();
  },

  deleteReceipt: async (receiptId: string) => {
    const response = await fetch(`${API_BASE_URL}/${receiptId}`, {
      method: 'DELETE',
      headers: getHeaders(),
    });

    if (!response.ok) {
      const errorData = await response.json();
      throw new Error(errorData.detail || 'Failed to delete receipt');
    }

    return await response.json();
  },

  updateReceiptItem: async (receiptId: string, itemId: string, payload: { name?: string, size?: number, quantity?: number, price_paid?: number }) => {
    const response = await fetch(`${API_BASE_URL}/${receiptId}/items/${itemId}`, {
      method: 'PUT',
      headers: getHeaders(),
      body: JSON.stringify(payload),
    });

    if (!response.ok) {
      const errorData = await response.json();
      throw new Error(errorData.detail || 'Failed to update receipt item');
    }

    return await response.json();
  },

  markReceiptAsPending: async (receiptId: string) => {
    const response = await fetch(`${API_BASE_URL}/${receiptId}/settle`, {
      method: 'PATCH',
      headers: getHeaders(),
    });

    if (!response.ok) {
      const errorData = await response.json();
      throw new Error(errorData.detail || 'Failed to mark as pending');
    }

    return await response.json();
  },

  confirmReceiptSettlement: async (receiptId: string, targetUserId: string) => {
    const response = await fetch(`${API_BASE_URL}/${receiptId}/settle-confirm/${targetUserId}`, {
      method: 'PATCH',
      headers: getHeaders(),
    });

    if (!response.ok) {
      const errorData = await response.json();
      throw new Error(errorData.detail || 'Failed to confirm settlement');
    }

    return await response.json();
  }
};
