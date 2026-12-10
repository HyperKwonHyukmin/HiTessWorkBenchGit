import React from 'react';
import { SlidersHorizontal } from 'lucide-react';
import AppCataloguePage from '../../components/analysis/AppCataloguePage';

export default function ParametricApps() {
  return (
    <AppCataloguePage
      mode="Parametric"
      title="Parametric Apps"
      icon={SlidersHorizontal}
      subtitle="설계 파라미터를 입력해 계산 결과를 바로 받는 앱입니다."
      accentColor="emerald"
    />
  );
}
