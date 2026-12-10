import { useCallback, useState } from 'react';
import MediaView from './components/MediaView';
import Overview from './components/Overview';
import { CORPUS } from '@corpus';
import { auditBridge } from './lib/audit-bridge';

type ViewName = 'overview' | 'media';

export default function App() {
  const profile = __GSB_PROFILE__;
  const corpus = CORPUS;
  const initialView: ViewName = new URLSearchParams(window.location.search).get('view') === 'media' ? 'media' : 'overview';
  const [view, setView] = useState<ViewName>(initialView);
  const [initialExhibitId, setInitialExhibitId] = useState(corpus.exhibits[0].id);

  const enterMedia = useCallback((exhibitId?: string) => {
    if (exhibitId) setInitialExhibitId(exhibitId);
    auditBridge.beginSwitch();
    setView('media');
  }, []);

  const exitMedia = useCallback(() => {
    setView('overview');
  }, []);

  return (
    <>
      <Overview profile={profile} corpus={corpus} onEnter={enterMedia} hidden={view === 'media'} />
      {view === 'media' ? (
        <MediaView
          profile={profile}
          corpus={corpus}
          initialExhibitId={initialExhibitId}
          onExit={exitMedia}
        />
      ) : null}
    </>
  );
}
