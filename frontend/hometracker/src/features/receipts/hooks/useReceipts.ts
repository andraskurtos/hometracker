import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { receiptService, type UIOwner, type UploadReceiptInput } from '@/services/receiptService';
import { queryKeys } from '@/features/shared/hooks/queryKeys';

export const useReceipts = (householdId: string | null) => {
  return useQuery({
    queryKey: [...queryKeys.receipts.list(), householdId],
    queryFn: () => receiptService.fetchReceipts(householdId!),
    enabled: !!householdId,
  });
};

export const useReceiptModels = () => {
  return useQuery({
    queryKey: queryKeys.receipts.models(),
    queryFn: () => receiptService.fetchModelsConfig(),
  });
};

export const useUploadReceipt = (householdId: string | null) => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: File | UploadReceiptInput) => {
      if (input instanceof File) {
        return receiptService.uploadReceipt(householdId!, input);
      }
      return receiptService.uploadReceipt(householdId!, input.file, {
        modelId: input.modelId,
        multimodal: input.multimodal,
        validate: input.validate,
        ocrEngine: input.ocrEngine,
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.receipts.list() });
    },
  });
};

export const useUpdateItemOwners = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ receiptId, itemId, owners }: { receiptId: string; itemId: string; owners: UIOwner[] }) => 
      receiptService.updateItemOwners(receiptId, itemId, owners),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.receipts.list() });
      queryClient.invalidateQueries({ queryKey: ['receipts', 'debts', variables.receiptId] });
    },
  });
};

export const useDeleteReceipt = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (receiptId: string) => receiptService.deleteReceipt(receiptId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.receipts.list() });
    },
  });
};

export const useUpdateReceiptItem = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ receiptId, itemId, payload }: { receiptId: string; itemId: string; payload: { name?: string, size?: number, quantity?: number, price_paid?: number } }) => 
      receiptService.updateReceiptItem(receiptId, itemId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.receipts.list() });
    },
  });
};

export const useMarkAsPending = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (receiptId: string) => receiptService.markReceiptAsPending(receiptId),
    onSuccess: (_, receiptId) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.receipts.list() });
      queryClient.invalidateQueries({ queryKey: ['receipts', 'debts', receiptId] });
    },
  });
};

export const useConfirmSettlement = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ receiptId, targetUserId }: { receiptId: string; targetUserId: string }) => 
      receiptService.confirmReceiptSettlement(receiptId, targetUserId),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.receipts.list() });
      queryClient.invalidateQueries({ queryKey: ['receipts', 'debts', variables.receiptId] });
    },
  });
};

export const useReceiptDebts = (receiptId: string | null) => {
  return useQuery({
    queryKey: ['receipts', 'debts', receiptId],
    queryFn: () => receiptService.fetchReceiptDebts(receiptId!),
    enabled: !!receiptId,
  });
};
