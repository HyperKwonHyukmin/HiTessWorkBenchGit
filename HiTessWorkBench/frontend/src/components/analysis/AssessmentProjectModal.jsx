import React, { useEffect, useState } from 'react';
import { CheckCircle2, RefreshCw, FileOutput, Download, FileText, FileCode, FileX, Eye, BookOpen } from 'lucide-react';
import { exportAssessmentXlsx, downloadFileBlob } from '../../api/analysis';
import { extractFilename } from '../../utils/fileHelper';
import Modal from '../ui/Modal';
import Button from '../ui/Button';
import { useToast } from '../../contexts/ToastContext';
import AssessmentBundleSave from './AssessmentBundleSave';

/**
 * @param {object} props
 * @param {object} props.project
 * @param {() => void} props.onClose
 * @param {() => void} [props.onViewResultModel] - 제공 시 상단에 "결과 모델 보기" 버튼 노출
 *   (MyProjects 등 과거 프로젝트 이력에서만 사용; TrussAssessment 즉시 결과 모달에서는 미전달)
 * @param {() => void} [props.onOpenResult] - 제공 시 '결과 화면에서 열기' 버튼 노출(My Projects → Truss Assessment 페이지)
 * @param {(project: object) => void} [props.onSendToLogbook] - 제공 시 '내 해석 LogBook 으로 보내기' 버튼(성공한 해석만, LogBook 65)
 * @param {(kind: string) => void} [props.onDownloaded] - 파일을 실제로 받았을 때(Excel·원본) 호출.
 *   TrussAssessment 의 '보고서 저장' 단계 완료 표시에 쓴다(단계는 실제 사건으로만 완료).
 */
export default function AssessmentProjectModal({ project, onClose, onViewResultModel, onDownloaded, onOpenResult, onSendToLogbook }) {
  const { showToast } = useToast();
  const [downloading, setDownloading] = useState({});
  const [filesMissing, setFilesMissing] = useState(project?.files_available === false);

  useEffect(() => {
    setFilesMissing(project?.files_available === false);
  }, [project?.id, project?.files_available]);

  const handleXlsxDownload = async (jsonPath, label) => {
    if (filesMissing) return;
    setDownloading(prev => ({ ...prev, [label]: true }));
    try {
      const response = await exportAssessmentXlsx(jsonPath);
      const baseName = extractFilename(jsonPath).replace(/\.json$/i, '');
      const filename  = `${baseName}_Results.xlsx`;
      const blobUrl   = window.URL.createObjectURL(new Blob([response.data]));
      const link      = document.createElement('a');
      link.href = blobUrl;
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(blobUrl);
      onDownloaded?.('excel');
    } catch (error) {
      console.error('Excel export failed:', error);
      if (error?.response?.status === 404) {
        setFilesMissing(true);
        return;
      }
      showToast('Excel 파일 생성에 실패했습니다.', 'error');
    } finally {
      setDownloading(prev => ({ ...prev, [label]: false }));
    }
  };

  const handleRawDownload = async (filePath, label, keyPrefix) => {
    if (filesMissing) return;
    const downKey = `${keyPrefix}_${label}`;
    setDownloading(prev => ({ ...prev, [downKey]: true }));
    try {
      const response = await downloadFileBlob(filePath);
      const filename = extractFilename(filePath);
      const blobUrl = window.URL.createObjectURL(new Blob([response.data]));
      const link = document.createElement('a');
      link.href = blobUrl;
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(blobUrl);
      onDownloaded?.(keyPrefix);
    } catch (error) {
      console.error(`${keyPrefix} download failed:`, error);
      if (error?.response?.status === 404) {
        setFilesMissing(true);
        return;
      }
      showToast(`${keyPrefix} 파일 다운로드에 실패했습니다.`, 'error');
    } finally {
      setDownloading(prev => ({ ...prev, [downKey]: false }));
    }
  };

  const jsonFiles = project?.result_info
    ? Object.entries(project.result_info).filter(([k]) => k.startsWith('JSON_'))
    : [];
  const f06Files = project?.result_info
    ? Object.entries(project.result_info).filter(([k]) => k.startsWith('F06_'))
    : [];
  const op2Files = project?.result_info
    ? Object.entries(project.result_info).filter(([k]) => k.startsWith('OP2_'))
    : [];

  return (
    <Modal
      isOpen={!!project}
      onClose={onClose}
      title="해석 완료 및 파일 다운로드"
      size="lg"
      footer={
        <div className="flex justify-end gap-2">
          {onSendToLogbook && project?.status === 'Success' && !filesMissing && (
            <Button variant="secondary" size="md" onClick={() => onSendToLogbook(project)}>
              <BookOpen size={15} aria-hidden="true" />
              LogBook 으로 보내기
            </Button>
          )}
          <Button variant="primary" size="md" onClick={onClose}>닫기</Button>
        </div>
      }
    >
      <div className="p-6">
        {/* Job ID 표시 */}
        <p className="text-xs text-slate-400 font-mono mb-5 flex items-center gap-2">
          <CheckCircle2 size={14} className="text-emerald-500" />
          Job ID: {project?.id}
        </p>

        {/* 결과 화면에서 열기 — 앱 페이지로 가서 판정·3D·결과 표·보고서를 이어서 본다 */}
        {onOpenResult && !filesMissing && (
          <button
            type="button"
            onClick={onOpenResult}
            className="w-full mb-3 py-3 rounded-xl flex items-center justify-center gap-2 border border-slate-300 bg-white text-sm font-semibold text-slate-800 hover:bg-slate-50 transition-colors cursor-pointer"
          >
            <FileOutput size={16} /> 결과 화면에서 열기
          </button>
        )}

        {/* 결과 모델 뷰어 진입 버튼 (MyProjects 등 외부에서 onViewResultModel 핸들러가 전달될 때만 노출) */}
        {onViewResultModel && !filesMissing && project?.result_info?.bdf && (
          <button
            onClick={onViewResultModel}
            className="w-full mb-5 py-4 rounded-xl flex items-center justify-center gap-3 bg-gradient-to-r from-emerald-700 to-emerald-600 hover:from-emerald-600 hover:to-emerald-500 text-white font-bold shadow-md hover:shadow-lg hover:-translate-y-0.5 transition-all duration-200 cursor-pointer group"
          >
            <Eye size={20} className="group-hover:scale-110 transition-transform" />
            <span>결과 모델 보기 (3D)</span>
            <span className="text-[10px] font-medium text-emerald-100 hidden sm:inline">— 요소별 Assessment 색상 시각화</span>
          </button>
        )}

        {filesMissing ? (
          <div className="flex items-center gap-3 p-4 bg-slate-50 border border-slate-200 rounded-xl text-slate-500">
            <FileX size={18} className="text-slate-400 shrink-0" />
            <div>
              <p className="text-sm font-bold text-slate-600">파일 없음</p>
              <p className="text-xs text-slate-400 mt-0.5">해당 해석의 작업 폴더 또는 결과 파일이 서버에서 삭제되었습니다.</p>
            </div>
          </div>
        ) : (
        <div className="space-y-6">
          {/* 한 폴더에 모두 저장 — 폴더를 한 번 고르면 아래 파일을 모두 그 폴더에 받는다(Electron 에서만) */}
          <AssessmentBundleSave
            resultInfo={project?.result_info}
            onSaved={() => onDownloaded?.('bundle')}
            onFilesMissing={() => setFilesMissing(true)}
          />

          {jsonFiles.length > 0 && (
            <div className="space-y-3">
              <p className="text-xs text-slate-500 mb-4">
                아래 버튼을 클릭하면 JSON 결과를 기반으로 Excel 파일을 생성하여 다운로드합니다.<br/>
                <span className="text-slate-400">시트 구성: Load Case별 Summary / Element Assessment / Distribution Panel / Side Support</span>
              </p>
              {jsonFiles.map(([key, jsonPath]) => {
                const label = key.replace(/^JSON_/i, '');
                const isLoading = downloading[label];
                return (
                  <button
                    key={key}
                    onClick={() => handleXlsxDownload(jsonPath, label)}
                    disabled={isLoading}
                    className={`w-full flex items-center justify-between p-4 border-2 rounded-xl transition-all duration-200 group cursor-pointer ${
                      isLoading
                        ? 'border-emerald-300 bg-emerald-50 cursor-wait'
                        : 'border-emerald-200 hover:border-emerald-500 hover:bg-emerald-50'
                    }`}
                  >
                    <div className="flex items-center gap-3">
                      <div className={`p-2.5 rounded-xl transition-colors ${
                        isLoading
                          ? 'bg-emerald-200 text-emerald-700'
                          : 'bg-emerald-100 text-emerald-600 group-hover:bg-emerald-500 group-hover:text-white'
                      }`}>
                        {isLoading
                          ? <RefreshCw size={20} className="animate-spin"/>
                          : <FileOutput size={20}/>
                        }
                      </div>
                      <div className="text-left">
                        <p className="text-sm font-bold text-slate-700">{label}.xlsx</p>
                        <p className="text-[10px] text-slate-400">
                          {isLoading ? 'DRM 문제로 XLSX 파일 직접 생성 중..' : '클릭하여 Excel 다운로드'}
                        </p>
                      </div>
                    </div>
                    <Download size={18} className={`transition-colors ${
                      isLoading ? 'text-emerald-400' : 'text-slate-300 group-hover:text-emerald-600'
                    }`}/>
                  </button>
                );
              })}
            </div>
          )}

          {f06Files.length > 0 && (
            <div className="space-y-3">
              <p className="text-xs text-slate-500 mb-2">Nastran 텍스트 출력 파일 (.f06)</p>
              {f06Files.map(([key, filePath]) => {
                const label = key.replace(/^F06_/i, '');
                const downKey = `F06_${label}`;
                const isLoading = downloading[downKey];
                return (
                  <button
                    key={key}
                    onClick={() => handleRawDownload(filePath, label, 'F06')}
                    disabled={isLoading}
                    className={`w-full flex items-center justify-between p-4 border-2 rounded-xl transition-all duration-200 group cursor-pointer ${
                      isLoading
                        ? 'border-blue-300 bg-blue-50 cursor-wait'
                        : 'border-blue-200 hover:border-blue-500 hover:bg-blue-50'
                    }`}
                  >
                    <div className="flex items-center gap-3">
                      <div className={`p-2.5 rounded-xl transition-colors ${
                        isLoading
                          ? 'bg-blue-200 text-blue-700'
                          : 'bg-blue-100 text-blue-600 group-hover:bg-blue-500 group-hover:text-white'
                      }`}>
                        {isLoading ? <RefreshCw size={20} className="animate-spin"/> : <FileText size={20}/>}
                      </div>
                      <div className="text-left">
                        <p className="text-sm font-bold text-slate-700">{label}.f06</p>
                        <p className="text-[10px] text-slate-400">Nastran 텍스트 출력 파일</p>
                      </div>
                    </div>
                    <Download size={18} className={`transition-colors ${
                      isLoading ? 'text-blue-400' : 'text-slate-300 group-hover:text-blue-600'
                    }`}/>
                  </button>
                );
              })}
            </div>
          )}

          {op2Files.length > 0 && (
            <div className="space-y-3">
              <p className="text-xs text-slate-500 mb-2">Nastran 바이너리 결과 파일 (.op2)</p>
              {op2Files.map(([key, filePath]) => {
                const label = key.replace(/^OP2_/i, '');
                const downKey = `OP2_${label}`;
                const isLoading = downloading[downKey];
                return (
                  <button
                    key={key}
                    onClick={() => handleRawDownload(filePath, label, 'OP2')}
                    disabled={isLoading}
                    className={`w-full flex items-center justify-between p-4 border-2 rounded-xl transition-all duration-200 group cursor-pointer ${
                      isLoading
                        ? 'border-violet-300 bg-violet-50 cursor-wait'
                        : 'border-violet-200 hover:border-violet-500 hover:bg-violet-50'
                    }`}
                  >
                    <div className="flex items-center gap-3">
                      <div className={`p-2.5 rounded-xl transition-colors ${
                        isLoading
                          ? 'bg-violet-200 text-violet-700'
                          : 'bg-violet-100 text-violet-600 group-hover:bg-violet-500 group-hover:text-white'
                      }`}>
                        {isLoading ? <RefreshCw size={20} className="animate-spin"/> : <FileCode size={20}/>}
                      </div>
                      <div className="text-left">
                        <p className="text-sm font-bold text-slate-700">{label}.op2</p>
                        <p className="text-[10px] text-slate-400">Nastran 바이너리 결과 파일</p>
                      </div>
                    </div>
                    <Download size={18} className={`transition-colors ${
                      isLoading ? 'text-violet-400' : 'text-slate-300 group-hover:text-violet-600'
                    }`}/>
                  </button>
                );
              })}
            </div>
          )}

          {jsonFiles.length === 0 && f06Files.length === 0 && op2Files.length === 0 && (
            <div className="text-center text-slate-500 py-8">결과 파일이 없습니다.</div>
          )}
        </div>
        )}
      </div>
    </Modal>
  );
}
