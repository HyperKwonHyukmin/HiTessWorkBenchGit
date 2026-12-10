import React from 'react';
import { Wrench } from 'lucide-react';
import AppCataloguePage from '../../components/analysis/AppCataloguePage';

export default function ProductivityApps() {
  return (
    <AppCataloguePage
      mode="Productivity"
      title="Productivity Apps"
      icon={Wrench}
      subtitle="모델과 결과 파일을 다루는 업무 보조 앱입니다."
      accentColor="amber"
    />
  );
}
