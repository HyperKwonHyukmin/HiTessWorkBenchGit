import React from 'react';
import { UploadCloud } from 'lucide-react';
import AppCataloguePage from '../../components/analysis/AppCataloguePage';

export default function NewAnalysis() {
  return (
    <AppCataloguePage
      mode="File"
      title="File-Based Apps"
      icon={UploadCloud}
      subtitle="입력 파일을 올려 서버에서 해석하는 앱입니다."
    />
  );
}
