import React from 'react';
import { PenTool } from 'lucide-react';
import AppCataloguePage from '../../components/analysis/AppCataloguePage';

export default function InteractiveApps() {
  return (
    <AppCataloguePage
      mode="Interactive"
      title="Interactive Apps"
      icon={PenTool}
      subtitle="화면에서 설계 정보를 입력하며 결과를 바로 확인하는 앱입니다."
      accentColor="violet"
    />
  );
}
