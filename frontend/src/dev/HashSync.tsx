// For the stand-alone dev scene entry (devMain.tsx): keeps a MemoryRouter's place in the URL hash.
// Route -> hash on navigation, hash -> route when the hash is edited by hand.
import { useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

const placeFromHash = () => location.hash.slice(1) || 'bakery';

export default function HashSync() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  useEffect(() => {
    const place = pathname.split('/').pop();
    if (place && place !== placeFromHash()) history.replaceState(null, '', '#' + place);
  }, [pathname]);
  useEffect(() => {
    const onHash = () => navigate('/dev/scene/' + placeFromHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, [navigate]);
  return null;
}
