import { useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useReceipts, useReceiptModels, useUploadReceipt, useDeleteReceipt, useMarkAsPending, useConfirmSettlement } from './useReceipts';
import { useHouseholdMembers, useMyHouseholds } from '../../households/hooks/useHouseholds';

export const useReceiptSplitterLogic = (householdId: string | null) => {
  const { t } = useTranslation();
  
  // Data Queries
  const { 
    data: serverReceipts = [], 
    isLoading: isLoadingReceipts, 
    refetch 
  } = useReceipts(householdId);

  const { data: modelsConfig } = useReceiptModels();
  const availableModels = modelsConfig?.models ?? [];
  const availableOcrEngines = modelsConfig?.ocrEngines ?? [];
  
  const { data: members = [] } = useHouseholdMembers(householdId);
  const { data: myHouseholds = [] } = useMyHouseholds(!!householdId);
  const currentHousehold = myHouseholds.find(h => h.id === householdId);
  
  const uploadMutation = useUploadReceipt(householdId);
  const deleteMutation = useDeleteReceipt();
  const markAsPendingMutation = useMarkAsPending();
  const confirmSettlementMutation = useConfirmSettlement();

  // UI State
  const [expandedIds, setExpandedIds] = useState<Set<number>>(new Set());
  const [closingReceiptIds, setClosingReceiptIds] = useState<Set<number>>(new Set());
  const [activeSplitId, setActiveSplitId] = useState<{ receiptId: string, itemId: string } | null>(null);
  const [isModalOpen, setIsModalOpen] = useState<boolean>(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedModelIdOverride, setSelectedModelIdOverride] = useState<string | null>(null);
  const [isMultimodalOverride, setIsMultimodalOverride] = useState<boolean | null>(null);
  const [selectedOcrEngineOverride, setSelectedOcrEngineOverride] = useState<string | null>(null);
  const [isValidationEnabled, setIsValidationEnabled] = useState<boolean>(false);
  
  const fileInputRef = useRef<HTMLInputElement>(null);

  const defaultModel =
    availableModels.find(m => m.is_default && m.configured) ??
    availableModels.find(m => m.configured) ??
    availableModels[0];

  const defaultOcrEngine =
    availableOcrEngines.find(e => e.is_default)?.id ??
    availableOcrEngines[0]?.id ??
    'rapidocr';

  const selectedModelId = selectedModelIdOverride ?? defaultModel?.id ?? 'gemini';
  const selectedModel = availableModels.find(m => m.id === selectedModelId) ?? defaultModel;
  const selectedOcrEngine = selectedOcrEngineOverride ?? defaultOcrEngine;
  const isMultimodal =
    selectedModel && !selectedModel.supports_multimodal
      ? false
      : (isMultimodalOverride ?? (selectedModel?.supports_multimodal ?? true));

  const resetUploadSelections = () => {
    setSelectedFile(null);
    setSelectedModelIdOverride(null);
    setIsMultimodalOverride(null);
    setSelectedOcrEngineOverride(null);
    setIsValidationEnabled(false);
  };

  const handleModelChange = (modelId: string) => {
    setSelectedModelIdOverride(modelId);
    const nextModel = availableModels.find(m => m.id === modelId);
    if (nextModel && !nextModel.supports_multimodal) {
      setIsMultimodalOverride(false);
    } else {
      setIsMultimodalOverride(true);
    }
  };

  const setIsMultimodal = (value: boolean | ((prev: boolean) => boolean)) => {
    if (selectedModel && !selectedModel.supports_multimodal) {
      setIsMultimodalOverride(false);
      return;
    }
    setIsMultimodalOverride(prev => {
      const current = prev ?? (selectedModel?.supports_multimodal ?? true);
      return typeof value === 'function' ? value(current) : value;
    });
  };

  // Accordion Logic
  const toggleAccordion = (id: number) => {
    if (expandedIds.has(id)) {
      setClosingReceiptIds(new Set([id]));
      setTimeout(() => {
        setExpandedIds(prev => {
          const next = new Set(prev);
          next.delete(id);
          return next;
        });
        setClosingReceiptIds(new Set());
      }, 500);
    } else {
      setExpandedIds(prev => new Set([...prev, id]));
    }
  };

  // Upload Logic
  const handleUpload = async () => {
    if (!selectedFile) return;
    try {
      await uploadMutation.mutateAsync({
        file: selectedFile,
        modelId: selectedModelId,
        multimodal: isMultimodal,
        validate: isValidationEnabled,
        ocrEngine: isMultimodal ? undefined : selectedOcrEngine,
      });
      resetUploadSelections();
      setIsModalOpen(false);
    } catch (err) {
      alert(err instanceof Error ? err.message : t('groceries.errors.uploadFailed'));
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files.length > 0) {
      setSelectedFile(e.target.files[0]);
    }
  };

  const handleDeleteReceipt = async (receiptId: string) => {
    if (!window.confirm(t('common.confirmDelete'))) return;
    try {
      await deleteMutation.mutateAsync(receiptId);
    } catch (err) {
      alert(t('groceries.errors.deleteFailed'));
    }
  };

  const handleMarkAsPending = async (receiptId: string) => {
    try {
      await markAsPendingMutation.mutateAsync(receiptId);
    } catch (err) {
      alert(t('groceries.errors.settleFailed'));
    }
  };

  const handleConfirmSettlement = async (receiptId: string, targetUserId: string) => {
    try {
      await confirmSettlementMutation.mutateAsync({ receiptId, targetUserId });
    } catch (err) {
      alert(t('groceries.errors.confirmFailed'));
    }
  };

  const openUploadModal = () => setIsModalOpen(true);
  const closeUploadModal = () => {
    if (!uploadMutation.isPending) {
      setIsModalOpen(false);
      resetUploadSelections();
    }
  };

  return {
    // Data
    serverReceipts,
    members,
    currentHousehold,
    isLoading: isLoadingReceipts,
    isUploading: uploadMutation.isPending,
    isDeleting: deleteMutation.isPending,
    
    // Accordion
    expandedIds,
    closingReceiptIds,
    toggleAccordion,
    
    // Split State
    activeSplitId,
    setActiveSplitId,
    
    // Upload Modal
    isModalOpen,
    selectedFile,
    availableModels,
    availableOcrEngines,
    selectedModel,
    selectedModelId,
    selectedOcrEngine,
    setSelectedOcrEngine: setSelectedOcrEngineOverride,
    isMultimodal,
    setIsMultimodal,
    isValidationEnabled,
    setIsValidationEnabled,
    handleModelChange,
    fileInputRef,
    openUploadModal,
    closeUploadModal,
    handleUpload,
    handleFileChange,
    handleDeleteReceipt,
    handleMarkAsPending,
    handleConfirmSettlement,
    
    // Utils
    refetch,
    t
  };
};

export type ReceiptSplitterLogic = ReturnType<typeof useReceiptSplitterLogic>;
