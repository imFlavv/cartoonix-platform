import { useState, useEffect, lazy, Suspense } from "react";
import "@/App.css";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { Toaster } from "sonner";
import { AuthProvider } from "@/context/AuthContext";
import { LibraryProvider } from "@/context/LibraryContext";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import { AuthGate } from "@/components/AuthGate";
import { MaintenanceGate } from "@/components/MaintenanceGate";
import { SplashScreen } from "@/components/SplashScreen";
import { AnnouncementPopup } from "@/components/AnnouncementPopup";
import ChatWidget from "@/components/ChatWidget";
import SiteSnow from "@/components/SiteSnow";
import Craciun from "@/pages/Craciun";
import { api } from "@/lib/api";
import Home from "@/pages/Home";
import Browse from "@/pages/Browse";
import Login from "@/pages/Login";
import OAuthAuthorize from "@/pages/OAuthAuthorize";
import Register from "@/pages/Register";
import ResetPassword from "@/pages/ResetPassword";
import ShowDetail from "@/pages/ShowDetail";
import Watch from "@/pages/Watch";
import Plus from "@/pages/Plus";
import Profile from "@/pages/Profile";
import Settings from "@/pages/Settings";
import Help from "@/pages/Help";
import Terms from "@/pages/Terms";
import Privacy from "@/pages/Privacy";
import Rules from "@/pages/Rules";
import Cookies from "@/pages/Cookies";
import Lobby from "@/pages/Lobby";
import ChatRoom from "@/pages/ChatRoom";
import Announcements from "@/pages/Announcements";
import AnnouncementDetail from "@/pages/AnnouncementDetail";
import Spin from "@/pages/Spin";
import Rewards from "@/pages/Rewards";
import Clasament from "@/pages/Clasament";
import WatchParty from "@/pages/WatchParty";
import Cinema from "@/pages/Cinema";
import Concursuri from "@/pages/Concursuri";
import Admin from "@/pages/Admin";
import PaymentSuccess from "@/pages/PaymentSuccess";
import PaymentCancel from "@/pages/PaymentCancel";
import Donate from "@/pages/Donate";
import Shop from "@/pages/Shop";
import MySupport from "@/pages/MySupport";
import CastTest from "@/pages/CastTest";
import Changelog from "@/pages/Changelog";
import Feedback from "@/pages/Feedback";
import PublicProfile from "@/pages/PublicProfile";
import { useLocation } from "react-router-dom";
import WikiLayout from "@/wiki/WikiLayout";
import WikiHome from "@/wiki/pages/WikiHome";
import WikiArticlePage from "@/wiki/pages/WikiArticlePage";
import AnnouncementsPage from "@/wiki/pages/AnnouncementsPage";
import AnnouncementArticlePage from "@/wiki/pages/AnnouncementArticlePage";
import UpdatesPage from "@/wiki/pages/UpdatesPage";

// Cartoonix Land is code-split so it never bloats the main streaming bundle
const Land = lazy(() => import("@/pages/Land"));
const Halloween = lazy(() => import("@/pages/Halloween"));
// Cartoonix TV (Live) is also code-split — isolated from the main app bundle
const Live = lazy(() => import("@/pages/Live"));

// Cartoonix Wiki is a fully standalone public section — no chat widget / announcement popup there.
const GlobalWidgets = () => {
  const { pathname } = useLocation();
  if (pathname.startsWith("/wiki") || pathname.startsWith("/oauth")) return null;
  return (
    <>
      <AnnouncementPopup />
      <ChatWidget />
      <SiteSnow />
    </>
  );
};

function App() {
  const [showSplash, setShowSplash] = useState(() => !sessionStorage.getItem("cx_splash_seen"));

  useEffect(() => {
    if (!showSplash) return;
    const t = setTimeout(() => {
      sessionStorage.setItem("cx_splash_seen", "1");
      setShowSplash(false);
    }, 2800);
    return () => clearTimeout(t);
  }, [showSplash]);

  // Fetch UI settings (avatar frames on/off) and apply to <body>
  useEffect(() => {
    const applyUi = (framesEnabled) => {
      if (framesEnabled) {
        document.body.classList.remove("cx-no-avatar-frames");
      } else {
        document.body.classList.add("cx-no-avatar-frames");
      }
    };
    api.get("/settings/ui")
      .then((res) => applyUi(res.data?.avatar_frames_enabled !== false))
      .catch(() => applyUi(true));
    const onChange = (e) => applyUi(e.detail?.avatar_frames_enabled !== false);
    window.addEventListener("cx-ui-settings-changed", onChange);
    return () => window.removeEventListener("cx-ui-settings-changed", onChange);
  }, []);

  if (showSplash) return <SplashScreen />;

  return (
    <AuthProvider>
      <LibraryProvider>
        <Toaster position="top-center" theme="dark" richColors />
        <BrowserRouter>
          <MaintenanceGate>
            <AuthGate>
            <Routes>
            <Route path="/" element={<Navigate to="/home" replace />} />
            <Route path="/home" element={<Home />} />
            <Route path="/browse" element={<Browse />} />
            <Route path="/login" element={<Login />} />
            <Route path="/oauth/authorize" element={<OAuthAuthorize />} />
            <Route path="/register" element={<Register />} />
            <Route path="/reset-password" element={<ResetPassword />} />
            <Route path="/plus" element={<Plus />} />
            <Route path="/payment/success" element={<PaymentSuccess />} />
            <Route path="/payment/cancel" element={<PaymentCancel />} />
            <Route path="/doneaza" element={<ProtectedRoute><Donate /></ProtectedRoute>} />
            <Route path="/shop" element={<ProtectedRoute><Shop /></ProtectedRoute>} />
            <Route path="/help" element={<Help />} />
            <Route path="/termeni" element={<Terms />} />
            <Route path="/confidentialitate" element={<Privacy />} />
            <Route path="/regulament" element={<Rules />} />
            <Route path="/cookies" element={<Cookies />} />
            <Route path="/cast-test" element={<CastTest />} />
            <Route path="/changelog" element={<Changelog />} />
            <Route path="/feedback" element={<ProtectedRoute><Feedback /></ProtectedRoute>} />
            <Route path="/support" element={<ProtectedRoute><MySupport /></ProtectedRoute>} />
            <Route path="/land" element={<ProtectedRoute><Suspense fallback={<div className="h-screen flex items-center justify-center bg-[#63b7e4] text-white/80">Se încarcă Cartoonix Land...</div>}><Land /></Suspense></ProtectedRoute>} />
            <Route path="/craciun" element={<ProtectedRoute><Craciun /></ProtectedRoute>} />
            <Route path="/craciun/:section" element={<ProtectedRoute><Craciun /></ProtectedRoute>} />
            <Route path="/halloween" element={<ProtectedRoute><Suspense fallback={<div className="h-screen flex items-center justify-center bg-[#120a1e] text-white/70">Se încarcă evenimentul...</div>}><Halloween /></Suspense></ProtectedRoute>} />
            <Route path="/live" element={<ProtectedRoute><Suspense fallback={<div className="h-screen flex items-center justify-center bg-[#0a0a0a] text-white/70">Se pornește Cartoonix TV...</div>}><Live /></Suspense></ProtectedRoute>} />
            <Route path="/show/:id" element={<ShowDetail />} />
            <Route path="/watch/:id/:ep" element={<ProtectedRoute><Watch /></ProtectedRoute>} />
            <Route path="/profile" element={<ProtectedRoute><Profile /></ProtectedRoute>} />
            <Route path="/profile/:userId" element={<ProtectedRoute><PublicProfile /></ProtectedRoute>} />
            <Route path="/settings" element={<ProtectedRoute><Settings /></ProtectedRoute>} />
            <Route path="/lobby" element={<ProtectedRoute><Lobby /></ProtectedRoute>} />
            <Route path="/lobby/chat" element={<ProtectedRoute><ChatRoom /></ProtectedRoute>} />
            <Route path="/lobby/announcements" element={<ProtectedRoute><Announcements /></ProtectedRoute>} />
            <Route path="/lobby/announcements/:id" element={<ProtectedRoute><AnnouncementDetail /></ProtectedRoute>} />
            <Route path="/spin" element={<ProtectedRoute><Spin /></ProtectedRoute>} />
            <Route path="/lobby/rewards" element={<ProtectedRoute><Rewards /></ProtectedRoute>} />
            <Route path="/clasament" element={<ProtectedRoute><Clasament /></ProtectedRoute>} />
            <Route path="/watch-party" element={<ProtectedRoute><WatchParty /></ProtectedRoute>} />
            <Route path="/cinema" element={<ProtectedRoute><Cinema /></ProtectedRoute>} />
            <Route path="/concursuri" element={<ProtectedRoute><Concursuri /></ProtectedRoute>} />
            <Route path="/admin" element={<ProtectedRoute adminOnly><Admin /></ProtectedRoute>} />
            <Route path="/wiki" element={<WikiLayout><WikiHome /></WikiLayout>} />
            <Route path="/wiki/announcements" element={<WikiLayout><AnnouncementsPage /></WikiLayout>} />
            <Route path="/wiki/announcements/:slug" element={<WikiLayout><AnnouncementArticlePage /></WikiLayout>} />
            <Route path="/wiki/updates" element={<WikiLayout><UpdatesPage /></WikiLayout>} />
            <Route path="/wiki/:slug" element={<WikiLayout><WikiArticlePage /></WikiLayout>} />
            <Route path="*" element={<Navigate to="/home" replace />} />
            </Routes>
            </AuthGate>
            <GlobalWidgets />
          </MaintenanceGate>
        </BrowserRouter>
      </LibraryProvider>
    </AuthProvider>
  );
}

export default App;
