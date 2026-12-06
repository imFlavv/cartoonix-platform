import { useEffect, useState } from "react";
import { NavBar } from "@/components/NavBar";
import { api } from "@/lib/api";
import { CHANNELS } from "@/data/constants";
import { toast } from "sonner";
import { FolderSearch, Plus, Film, Lightbulb, Users, Pencil, ChevronUp, ChevronDown, ServerCog, Inbox, ImageOff, MessagesSquare, Megaphone, RotateCcw, Crown, Heart, Tv, Gift, MessageSquareHeart, BarChart3, Layers, Trash2, X, UserCheck, Ban, HandCoins } from "lucide-react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { AdminMembers } from "@/components/AdminMembers";
import { AdminTickets } from "@/components/AdminTickets";
import { AdminChat } from "@/components/AdminChat";
import { AdminAnnouncements } from "@/components/AdminAnnouncements";
import { AdminShowEditor } from "@/components/AdminShowEditor";
import { AdminRewards } from "@/components/AdminRewards";
import { AdminDonations } from "@/components/AdminDonations";
import { AdminDesktopApp } from "@/components/AdminDesktopApp";
import { AdminFeedback } from "@/components/AdminFeedback";
import { AdminSpin } from "@/components/AdminSpin";
import { AdminXmas } from "@/components/AdminXmas";
import { CinemaAdmin } from "@/components/CinemaAdmin";
import { AdminStats } from "@/components/AdminStats";
import { AdminPendingAccounts } from "@/components/AdminPendingAccounts";

const empty = {
  title: "",
  description: "",
  thumbnail: "",
  banner: "",
  category: "",
  channel: CHANNELS[0],
  year: "",
  genres: "",
  vps_path: "",
  audio_lang: "ro",
};

const Admin = () => {
  const [form, setForm] = useState(empty);
  const [shows, setShows] = useState([]);
  const [busy, setBusy] = useState(false);
  const [detected, setDetected] = useState(null);
  const [suggestions, setSuggestions] = useState([]);
  const [editingShow, setEditingShow] = useState(null);
  const [maintenance, setMaintenance] = useState(false);
  const [spinPage, setSpinPage] = useState(false);
  const [visionPage, setVisionPage] = useState(false);
  const [playersDisabled, setPlayersDisabled] = useState(false);
  const [avatarFrames, setAvatarFrames] = useState(true);
  const [donateEnabled, setDonateEnabled] = useState(true);
  const [donationBonus, setDonationBonus] = useState(0);
  const [savingDonationBonus, setSavingDonationBonus] = useState(false);
  const [halloween, setHalloween] = useState(false);
  const [promo, setPromo] = useState({ enabled: false, title: "", message: "", price_old: "", price_new: "", cta_label: "", cta_link: "/plus" });
  const [savingPromo, setSavingPromo] = useState(false);
  const [chatWidget, setChatWidget] = useState({ enabled: false, text: "", image_url: "", link: "/lobby/chat" });
  const [savingWidget, setSavingWidget] = useState(false);
  const [plusWidget, setPlusWidget] = useState({ enabled: false, text: "", image_url: "", link: "/plus" });
  const [savingPlusWidget, setSavingPlusWidget] = useState(false);
  const [donateWidget, setDonateWidget] = useState({ enabled: false, text: "", image_url: "", link: "https://cartoonix.ro/doneaza" });
  const [savingDonateWidget, setSavingDonateWidget] = useState(false);
  const [resettingAvatars, setResettingAvatars] = useState(false);
  const [addShowOpen, setAddShowOpen] = useState(false);
  const [multiSeason, setMultiSeason] = useState(false);
  const [seasonRows, setSeasonRows] = useState([{ label: "Sezonul 1", path: "" }]);
  const [detectingSeasons, setDetectingSeasons] = useState(false);

  const resetAvatars = async () => {
    if (!window.confirm("Sigur vrei să resetezi avatarul TUTUROR utilizatorilor la cel default? Acțiunea este ireversibilă.")) return;
    setResettingAvatars(true);
    try {
      const { data } = await api.post("/admin/reset-avatars");
      toast.success(`${data.updated} avatare resetate la cel default`);
    } catch {
      toast.error("Eroare la resetarea avatarelor");
    } finally {
      setResettingAvatars(false);
    }
  };

  const load = () => api.get("/shows", { params: { full: true } }).then((res) => setShows(res.data));
  const loadSuggestions = () => api.get("/admin/suggestions").then((res) => setSuggestions(res.data)).catch(() => {});
  useEffect(() => {
    load();
    loadSuggestions();
    api.get("/settings/maintenance").then((res) => setMaintenance(res.data.enabled)).catch(() => {});
    api.get("/settings/spin-page").then((res) => setSpinPage(!!res.data.enabled)).catch(() => {});
    api.get("/settings/vision-page").then((res) => setVisionPage(res.data.enabled)).catch(() => {});
    api.get("/settings/players").then((res) => setPlayersDisabled(!!res.data.disabled)).catch(() => {});
    api.get("/settings/ui").then((res) => setAvatarFrames(res.data.avatar_frames_enabled !== false)).catch(() => {});
    api.get("/settings/donate").then((res) => setDonateEnabled(res.data.enabled !== false)).catch(() => {});
    api.get("/settings/donation-bonus").then((res) => setDonationBonus(Number(res.data.percent) || 0)).catch(() => {});
    api.get("/settings/halloween").then((res) => setHalloween(!!res.data.enabled)).catch(() => {});
    api.get("/settings/promo-popup").then((res) => setPromo(res.data)).catch(() => {});
    api.get("/settings/chat-widget").then((res) => setChatWidget(res.data)).catch(() => {});
    api.get("/settings/plus-widget").then((res) => setPlusWidget(res.data)).catch(() => {});
    api.get("/settings/donate-widget").then((res) => setDonateWidget(res.data)).catch(() => {});
  }, []);

  const savePromo = async (override) => {
    const payload = { ...promo, ...(override || {}) };
    setSavingPromo(true);
    try {
      await api.post("/admin/promo-popup", payload);
      setPromo(payload);
      toast.success("Popup salvat");
    } catch {
      toast.error("Eroare la salvarea popup-ului");
    } finally {
      setSavingPromo(false);
    }
  };
  const setP = (k, v) => setPromo((p) => ({ ...p, [k]: v }));

  const saveWidget = async (override) => {
    const payload = { ...chatWidget, ...(override || {}) };
    setSavingWidget(true);
    try {
      await api.post("/admin/chat-widget", payload);
      setChatWidget(payload);
      toast.success("Caseta chat salvată");
    } catch {
      toast.error("Eroare la salvarea casetei");
    } finally {
      setSavingWidget(false);
    }
  };
  const setW = (k, v) => setChatWidget((w) => ({ ...w, [k]: v }));

  const savePlusWidget = async (override) => {
    const payload = { ...plusWidget, ...(override || {}) };
    setSavingPlusWidget(true);
    try {
      await api.post("/admin/plus-widget", payload);
      setPlusWidget(payload);
      toast.success("Caseta PLUS salvată");
    } catch {
      toast.error("Eroare la salvarea casetei PLUS");
    } finally {
      setSavingPlusWidget(false);
    }
  };
  const setPW = (k, v) => setPlusWidget((w) => ({ ...w, [k]: v }));

  const saveDonateWidget = async (override) => {
    const payload = { ...donateWidget, ...(override || {}) };
    setSavingDonateWidget(true);
    try {
      await api.post("/admin/donate-widget", payload);
      setDonateWidget(payload);
      toast.success("Caseta Donează salvată");
    } catch {
      toast.error("Eroare la salvarea casetei Donează");
    } finally {
      setSavingDonateWidget(false);
    }
  };
  const setDW = (k, v) => setDonateWidget((w) => ({ ...w, [k]: v }));

  const toggleSpinPage = async (val) => {
    try {
      await api.post("/admin/spin-page", { enabled: val });
      setSpinPage(val);
      toast.success(val ? "Roata norocului (/spin) este ACTIVĂ" : "Roata norocului (/spin) a fost dezactivată");
    } catch {
      toast.error("Eroare");
    }
  };

  const toggleMaintenance = async (val) => {
    try {
      await api.post("/admin/maintenance", { enabled: val });
      setMaintenance(val);
      toast.success(val ? "Mentenanță ACTIVATĂ - platforma e blocată pentru utilizatori" : "Mentenanță dezactivată");
    } catch {
      toast.error("Eroare");
    }
  };

  const toggleVisionPage = async (val) => {
    try {
      await api.post("/admin/vision-page", { enabled: val });
      setVisionPage(val);
      toast.success(val ? "Pagina „Viitorul Cartoonix” ACTIVATĂ" : "Pagina „Viitorul Cartoonix” dezactivată");
    } catch {
      toast.error("Eroare");
    }
  };

  const togglePlayers = async (val) => {
    try {
      await api.post("/admin/players-disabled", { enabled: val });
      setPlayersDisabled(val);
      toast.success(val ? "Playere DEZACTIVATE - episoadele afișează „Momentan indisponibil”" : "Playere reactivate - episoadele pot fi vizionate");
    } catch {
      toast.error("Eroare");
    }
  };

  const toggleAvatarFrames = async (val) => {
    try {
      await api.post("/admin/settings/ui", { avatar_frames_enabled: val });
      setAvatarFrames(val);
      // Broadcast to App.js so it updates the <body> class instantly
      window.dispatchEvent(new CustomEvent("cx-ui-settings-changed", { detail: { avatar_frames_enabled: val } }));
      toast.success(val ? "Rame avatar activate" : "Rame avatar dezactivate");
    } catch {
      toast.error("Eroare");
    }
  };

  const toggleDonate = async (val) => {
    try {
      await api.post("/admin/settings/donate", { enabled: val });
      setDonateEnabled(val);
      window.dispatchEvent(new CustomEvent("cx-donate-settings-changed", { detail: { enabled: val } }));
      toast.success(val ? "Donațiile sunt active" : "Donațiile au fost dezactivate (vizibile doar pentru admini)");
    } catch {
      toast.error("Eroare");
    }
  };

  const saveDonationBonus = async () => {
    const pct = Math.max(0, Number(donationBonus) || 0);
    setSavingDonationBonus(true);
    try {
      await api.post("/admin/settings/donation-bonus", { percent: pct });
      setDonationBonus(pct);
      toast.success(pct > 0 ? `Bonus de +${pct}% NIX activ la donații` : "Bonus NIX dezactivat");
    } catch {
      toast.error("Eroare la salvarea bonusului");
    } finally {
      setSavingDonationBonus(false);
    }
  };

  const toggleHalloween = async (val) => {
    try {
      await api.post("/admin/settings/halloween", { enabled: val });
      setHalloween(val);
      toast.success(val ? "Modul Halloween ACTIVAT pe Cartoonix Land 🎃" : "Modul Halloween dezactivat");
    } catch {
      toast.error("Eroare");
    }
  };

  const [precalc, setPrecalc] = useState(null);


  const [startingPrecalc, setStartingPrecalc] = useState(false);

  const loadPrecalcStatus = async () => {
    try {
      const { data } = await api.get("/admin/live/precalc-durations/status");
      setPrecalc(data);
      return data;
    } catch { return null; }
  };

  useEffect(() => {
    loadPrecalcStatus();
    const t = setInterval(() => {
      setPrecalc((p) => {
        if (p?.running) loadPrecalcStatus();
        return p;
      });
    }, 2000);
    return () => clearInterval(t);
  }, []);

  const startPrecalc = async () => {
    setStartingPrecalc(true);
    try {
      const { data } = await api.post("/admin/live/precalc-durations");
      setPrecalc(data.status || null);
      if (data.already_running) toast.info("Recalcularea rulează deja");
      else toast.success("Recalcularea duratelor a pornit");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Eroare la pornirea recalculării");
    } finally {
      setStartingPrecalc(false);
    }
  };

  const move = async (index, dir) => {
    const arr = [...shows];
    const j = index + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[index], arr[j]] = [arr[j], arr[index]];
    setShows(arr);
    try {
      await api.post("/admin/shows/reorder", { ordered_ids: arr.map((s) => s.id) });
      toast.success("Ordine actualizată");
    } catch {
      toast.error("Nu s-a putut reordona");
      load();
    }
  };

  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));

  const [detecting, setDetecting] = useState(false);
  const [importAllPath, setImportAllPath] = useState("");
  const [importingAll, setImportingAll] = useState(false);
  const [importResult, setImportResult] = useState(null);

  // Import în masă: fiecare subfolder din folderul părinte devine un desen.
  const importAll = async () => {
    if (!importAllPath.trim()) {
      toast.error("Introdu path-ul folderului părinte (ex: /media/videos)");
      return;
    }
    setImportingAll(true);
    setImportResult(null);
    try {
      const { data } = await api.post("/admin/import-all", { folder: importAllPath.trim() });
      setImportResult(data);
      toast.success(`${data.created_count} desene create · ${data.total_episodes} episoade · ${data.skipped_count} sărite`);
      load();
    } catch (err) {
      toast.error(err.response?.data?.detail || "Eroare la importul în masă");
    } finally {
      setImportingAll(false);
    }
  };


  // Detectare reală a episoadelor .mp4 dintr-un folder de pe VPS (VIDEO_DIR).
  const detectEpisodes = async () => {
    if (!form.vps_path.trim()) {
      toast.error("Introdu path-ul folderului de pe VPS");
      return;
    }
    setDetecting(true);
    try {
      const { data } = await api.post("/admin/import-folder", { folder: form.vps_path.trim() });
      if (!data.episodes?.length) {
        setDetected([]);
        toast.error("Niciun fișier video găsit în folder");
        return;
      }
      setDetected(data.episodes);
      toast.success(`${data.count} episoade detectate din ${data.folder}`);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Eroare la detectarea episoadelor");
    } finally {
      setDetecting(false);
    }
  };

  const addSeasonRow = () => {
    setSeasonRows((rows) => [...rows, { label: `Sezonul ${rows.length + 1}`, path: "" }]);
  };
  const removeSeasonRow = (i) => {
    setSeasonRows((rows) => rows.filter((_, idx) => idx !== i));
  };
  const updateSeasonRow = (i, key, val) => {
    setSeasonRows((rows) => rows.map((r, idx) => (idx === i ? { ...r, [key]: val } : r)));
  };

  // Detectare pe mai multe sezoane: fiecare rând are propriul path de folder,
  // episoadele sunt concatenate în ordine și renumerotate global.
  const detectAllSeasons = async () => {
    const rows = seasonRows.filter((r) => r.path.trim());
    if (rows.length === 0) {
      toast.error("Adaugă cel puțin un path de sezon");
      return;
    }
    setDetectingSeasons(true);
    try {
      let all = [];
      for (const row of rows) {
        const { data } = await api.post("/admin/import-season", {
          folder: row.path.trim(),
          season_label: row.label.trim() || "Sezon",
        });
        all = all.concat(data.episodes || []);
      }
      const renumbered = all.map((ep, i) => ({ ...ep, number: i + 1 }));
      setDetected(renumbered);
      toast.success(`${renumbered.length} episoade detectate din ${rows.length} sezoane`);
    } catch (err) {
      toast.error(err.response?.data?.detail || "Eroare la detectarea sezoanelor");
    } finally {
      setDetectingSeasons(false);
    }
  };

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const payload = {
        ...form,
        genres: form.genres.split(",").map((g) => g.trim()).filter(Boolean),
        episodes: detected || [],
      };
      await api.post("/admin/shows", payload);
      toast.success("Desen adăugat!");
      setForm(empty);
      setDetected(null);
      setMultiSeason(false);
      setSeasonRows([{ label: "Sezonul 1", path: "" }]);
      setAddShowOpen(false);
      load();
    } catch (err) {
      toast.error(err.response?.data?.detail || "Eroare la salvare");
    } finally {
      setBusy(false);
    }
  };

  const input = "w-full px-4 py-2.5 rounded-lg bg-white/5 border border-white/10 text-white placeholder:text-white/40 focus:outline-none focus:ring-2 focus:ring-[#ffcc00]";

  return (
    <div className="min-h-screen bg-[#0a0a0a] text-white">
      <NavBar />
      <div className="pt-24 px-4 md:px-12 pb-16 max-w-7xl mx-auto">
        <h1 className="font-display text-4xl md:text-5xl mb-8">Panou Admin</h1>

        <Tabs defaultValue="shows">
          <TabsList className="bg-[#141414] border border-white/10 mb-6">
            <TabsTrigger value="shows" data-testid="admin-tab-shows" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <Film className="h-4 w-4 mr-2" /> Desene
            </TabsTrigger>
            <TabsTrigger value="suggestions" data-testid="admin-tab-suggestions" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <Lightbulb className="h-4 w-4 mr-2" /> Sugestii{suggestions.length ? ` (${suggestions.length})` : ""}
            </TabsTrigger>
            <TabsTrigger value="members" data-testid="admin-tab-members" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <Users className="h-4 w-4 mr-2" /> Membri
            </TabsTrigger>
            <TabsTrigger value="accounts" data-testid="admin-tab-accounts" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <UserCheck className="h-4 w-4 mr-2" /> Aprobări
            </TabsTrigger>
            <TabsTrigger value="tickets" data-testid="admin-tab-tickets" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <Inbox className="h-4 w-4 mr-2" /> Solicitări
            </TabsTrigger>
            <TabsTrigger value="chat" data-testid="admin-tab-chat" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <MessagesSquare className="h-4 w-4 mr-2" /> Chat
            </TabsTrigger>
            <TabsTrigger value="announcements" data-testid="admin-tab-announcements" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <Megaphone className="h-4 w-4 mr-2" /> Anunțuri
            </TabsTrigger>
            <TabsTrigger value="rewards" data-testid="admin-tab-rewards" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <Gift className="h-4 w-4 mr-2" /> Recompense
            </TabsTrigger>
            <TabsTrigger value="donations" data-testid="admin-tab-donations" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <HandCoins className="h-4 w-4 mr-2" /> Donații
            </TabsTrigger>
            <TabsTrigger value="xmas" data-testid="admin-tab-xmas" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              🎄 Scrisori & Crăciun
            </TabsTrigger>
            <TabsTrigger value="spin" data-testid="admin-tab-spin" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <Gift className="h-4 w-4 mr-2" /> Mystery Box
            </TabsTrigger>
            <TabsTrigger value="cinema" data-testid="admin-tab-cinema" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <Film className="h-4 w-4 mr-2" /> Cinema
            </TabsTrigger>
            <TabsTrigger value="platform" data-testid="admin-tab-platform" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <ServerCog className="h-4 w-4 mr-2" /> Platformă
            </TabsTrigger>
            <TabsTrigger value="feedback" data-testid="admin-tab-feedback" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <MessageSquareHeart className="h-4 w-4 mr-2" /> Feedback
            </TabsTrigger>
            <TabsTrigger value="stats" data-testid="admin-tab-stats" className="data-[state=active]:bg-[#ec1c24] data-[state=active]:text-white">
              <BarChart3 className="h-4 w-4 mr-2" /> Statistici
            </TabsTrigger>
          </TabsList>

          <TabsContent value="shows">
            <div className="bg-[#141414] border border-[#ffcc00]/30 rounded-2xl p-6 mb-8">
              <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><FolderSearch className="h-6 w-6 text-[#ffcc00]" /> Import rapid (Importă tot)</h2>
              <p className="text-sm text-white/50 mb-4">Introdu folderul <b>părinte</b> de pe VPS. Fiecare subfolder devine automat un desen, cu episoadele lui (inclusiv sezoane, dacă are subfoldere). Desenele care există deja (după titlu) sunt sărite.</p>
              <div className="flex gap-2">
                <input
                  data-testid="admin-import-all-path"
                  placeholder="Folder părinte (ex: /media/videos sau /mnt/cartoonix-storage/desene)"
                  value={importAllPath}
                  onChange={(e) => setImportAllPath(e.target.value)}
                  className={input}
                />
                <button
                  type="button"
                  data-testid="admin-import-all-btn"
                  onClick={importAll}
                  disabled={importingAll}
                  className="shrink-0 px-6 rounded-lg bg-[#ffcc00] text-black font-bold hover:bg-[#ffd633] transition-colors duration-200 flex items-center gap-2 disabled:opacity-60"
                >
                  <FolderSearch className="h-5 w-5" /> {importingAll ? "Se importă..." : "Importă tot"}
                </button>
              </div>
              {importResult && (
                <div data-testid="admin-import-all-result" className="mt-4 text-xs space-y-1 max-h-48 overflow-y-auto pr-1">
                  <p className="text-[#22c55e] font-semibold">{importResult.created_count} desene create ({importResult.total_episodes} episoade)</p>
                  {(importResult.created || []).map((c, i) => (
                    <p key={`c-${i}`} className="text-white/70 truncate">
                      ✓ {c.title} — {c.episodes} ep.{c.seasons?.length ? ` · sezoane: ${c.seasons.join(", ")}` : ""}
                    </p>
                  ))}
                  {(importResult.skipped || []).map((s, i) => (
                    <p key={`s-${i}`} className="text-white/40 truncate">• sărit: {s.title || s.folder} ({s.reason})</p>
                  ))}
                </div>
              )}
            </div>

            <div className="grid md:grid-cols-2 gap-8">
              <div className="bg-[#141414] border border-white/10 rounded-2xl p-6 flex flex-col items-center justify-center text-center gap-4 min-h-[220px]">
                <div className="h-14 w-14 rounded-2xl bg-[#ec1c24]/15 flex items-center justify-center">
                  <Plus className="h-7 w-7 text-[#ec1c24]" />
                </div>
                <div>
                  <h2 className="font-display text-2xl mb-1">Adaugă desen</h2>
                  <p className="text-sm text-white/50">Completează detaliile unui desen nou, cu unul sau mai multe sezoane.</p>
                </div>
                <button
                  data-testid="admin-open-add-show"
                  onClick={() => setAddShowOpen(true)}
                  className="px-6 py-3 rounded-lg bg-[#ec1c24] font-bold hover:bg-[#ff2d36] transition-colors duration-200 flex items-center gap-2"
                >
                  <Plus className="h-5 w-5" /> Adaugă desen
                </button>
              </div>

              <div>
                <h2 className="font-display text-2xl mb-3">Desene existente ({shows.length})</h2>
                <p className="text-xs text-white/40 mb-3">Folosește săgețile pentru a schimba ordinea în platformă. Click pe creion pentru a edita titlul și episoadele.</p>
                <div className="space-y-2 max-h-[600px] overflow-y-auto pr-1">
                  {shows.map((s, i) => (
                    <div key={s.id} data-testid={`admin-show-${s.id}`} className="flex items-center gap-3 p-2 rounded-lg bg-[#141414] border border-white/5">
                      <div className="flex flex-col">
                        <button data-testid={`move-up-${s.id}`} disabled={i === 0} onClick={() => move(i, -1)} className="text-white/50 hover:text-white disabled:opacity-20"><ChevronUp className="h-4 w-4" /></button>
                        <button data-testid={`move-down-${s.id}`} disabled={i === shows.length - 1} onClick={() => move(i, 1)} className="text-white/50 hover:text-white disabled:opacity-20"><ChevronDown className="h-4 w-4" /></button>
                      </div>
                      <span className="text-xs text-white/30 w-4 text-center">{i + 1}</span>
                      <img src={s.thumbnail} alt={s.title} className="h-14 w-10 rounded object-cover" />
                      <div className="flex-1 min-w-0">
                        <p className="font-semibold truncate">{s.title}</p>
                        <p className="text-xs text-white/50">{s.channel} · {s.episodes?.length || 0} ep. · <span className="uppercase">{s.audio_lang || "ro"}</span></p>
                      </div>
                      <button data-testid={`edit-show-${s.id}`} onClick={() => setEditingShow(s)} className="h-9 w-9 flex items-center justify-center rounded-lg hover:bg-white/10 shrink-0">
                        <Pencil className="h-4 w-4" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            </div>

            <Dialog open={addShowOpen} onOpenChange={setAddShowOpen}>
              <DialogContent className="bg-[#141414] border border-white/10 text-white max-w-4xl max-h-[88vh] overflow-y-auto">
                <DialogHeader>
                  <DialogTitle className="font-display text-2xl">Adaugă desen</DialogTitle>
                </DialogHeader>
                <form onSubmit={submit} className="space-y-4">
                  <div className="grid md:grid-cols-2 gap-4">
                    <div className="space-y-3">
                      <input data-testid="admin-title" required placeholder="Titlu" value={form.title} onChange={(e) => set("title", e.target.value)} className={input} />
                      <textarea data-testid="admin-description" required placeholder="Descriere" value={form.description} onChange={(e) => set("description", e.target.value)} rows={3} className={input} />
                      <input data-testid="admin-thumbnail" required placeholder="URL thumbnail (poster)" value={form.thumbnail} onChange={(e) => set("thumbnail", e.target.value)} className={input} />
                      <input data-testid="admin-banner" placeholder="URL banner (opțional)" value={form.banner} onChange={(e) => set("banner", e.target.value)} className={input} />
                    </div>
                    <div className="space-y-3">
                      <div className="grid grid-cols-2 gap-3">
                        <select data-testid="admin-channel" value={form.channel} onChange={(e) => set("channel", e.target.value)} className={input}>
                          {CHANNELS.map((c) => <option key={c} value={c} className="bg-[#141414]">{c}</option>)}
                        </select>
                        <input data-testid="admin-year" placeholder="An" value={form.year} onChange={(e) => set("year", e.target.value)} className={input} />
                      </div>
                      <input data-testid="admin-category" required placeholder="Categorie (ex: Acțiune)" value={form.category} onChange={(e) => set("category", e.target.value)} className={input} />
                      <input data-testid="admin-genres" placeholder="Genuri (separate prin virgulă)" value={form.genres} onChange={(e) => set("genres", e.target.value)} className={input} />
                      <div>
                        <label className="text-xs text-white/50 mb-1 block">Audio</label>
                        <select data-testid="admin-audio-lang" value={form.audio_lang} onChange={(e) => set("audio_lang", e.target.value)} className={input}>
                          <option value="ro" className="bg-[#141414]">Română</option>
                          <option value="en" className="bg-[#141414]">Engleză</option>
                        </select>
                      </div>
                    </div>
                  </div>

                  <div className="border-t border-white/10 pt-4">
                    <div className="flex items-center justify-between mb-3">
                      <label className="flex items-center gap-2 text-sm font-semibold">
                        <Layers className="h-4 w-4 text-[#ffcc00]" /> Acest desen are mai multe sezoane
                      </label>
                      <Switch data-testid="admin-multi-season-toggle" checked={multiSeason} onCheckedChange={setMultiSeason} />
                    </div>

                    {!multiSeason ? (
                      <div className="flex gap-2">
                        <input data-testid="admin-vps-path" placeholder="Path folder (ex: /media/videos/ATOM sau /mnt/cartoonix-storage/desene/ATOM)" value={form.vps_path} onChange={(e) => set("vps_path", e.target.value)} className={input} />
                        <button type="button" data-testid="admin-detect" onClick={detectEpisodes} disabled={detecting} className="shrink-0 px-4 rounded-lg bg-white/10 hover:bg-white/20 transition-colors duration-200 flex items-center gap-1 text-sm font-semibold disabled:opacity-60">
                          <FolderSearch className="h-4 w-4" /> {detecting ? "Se scanează..." : "Detectează"}
                        </button>
                      </div>
                    ) : (
                      <div className="space-y-2">
                        <p className="text-xs text-white/50">Adaugă câte un path de folder pentru fiecare sezon (ex: /media/videos/ATOM/Sezonul 1).</p>
                        {seasonRows.map((row, i) => (
                          <div key={i} className="flex gap-2" data-testid={`admin-season-row-${i}`}>
                            <input
                              data-testid={`admin-season-label-${i}`}
                              placeholder="Denumire sezon"
                              value={row.label}
                              onChange={(e) => updateSeasonRow(i, "label", e.target.value)}
                              className={`${input} max-w-[180px]`}
                            />
                            <input
                              data-testid={`admin-season-path-${i}`}
                              placeholder="Path folder sezon"
                              value={row.path}
                              onChange={(e) => updateSeasonRow(i, "path", e.target.value)}
                              className={input}
                            />
                            <button
                              type="button"
                              data-testid={`admin-remove-season-${i}`}
                              onClick={() => removeSeasonRow(i)}
                              disabled={seasonRows.length === 1}
                              className="shrink-0 h-10 w-10 flex items-center justify-center rounded-lg bg-white/5 hover:bg-white/10 text-white/60 hover:text-[#ff5555] disabled:opacity-30 transition-colors"
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </div>
                        ))}
                        <div className="flex gap-2 pt-1">
                          <button type="button" data-testid="admin-add-season-row" onClick={addSeasonRow} className="px-4 py-2 rounded-lg bg-white/10 hover:bg-white/20 transition-colors text-sm font-semibold flex items-center gap-1.5">
                            <Plus className="h-4 w-4" /> Adaugă sezon
                          </button>
                          <button
                            type="button"
                            data-testid="admin-detect-seasons"
                            onClick={detectAllSeasons}
                            disabled={detectingSeasons}
                            className="px-4 py-2 rounded-lg bg-[#ffcc00] text-black font-bold hover:bg-[#ffd633] transition-colors text-sm flex items-center gap-1.5 disabled:opacity-60"
                          >
                            <FolderSearch className="h-4 w-4" /> {detectingSeasons ? "Se scanează..." : "Detectează toate sezoanele"}
                          </button>
                        </div>
                      </div>
                    )}

                    {detected && detected.length > 0 && (
                      <div data-testid="admin-detected" className="text-xs text-[#ffcc00] space-y-1 max-h-40 overflow-y-auto pr-1 mt-3">
                        <p className="font-semibold">{detected.length} episoade detectate:</p>
                        {detected.map((ep, i) => (
                          <p key={i} className="text-white/60 truncate">
                            {ep.season ? <span className="text-[#ffcc00]/70">[{ep.season}] </span> : null}
                            {ep.number}. {ep.title}{ep.duration ? <span className="text-white/40"> · {ep.duration}</span> : null}
                          </p>
                        ))}
                      </div>
                    )}
                  </div>

                  <button data-testid="admin-submit" type="submit" disabled={busy} className="w-full py-3 rounded-lg bg-[#ec1c24] font-bold hover:bg-[#ff2d36] transition-colors duration-200 disabled:opacity-60 flex items-center justify-center gap-2">
                    <Plus className="h-5 w-5" /> {busy ? "Se salvează..." : "Adaugă desen"}
                  </button>
                </form>
              </DialogContent>
            </Dialog>
          </TabsContent>

          <TabsContent value="suggestions">
            <h2 className="font-display text-2xl mb-4">Sugestii de la utilizatori ({suggestions.length})</h2>
            {suggestions.length === 0 ? (
              <div className="text-center py-16 text-white/40">
                <Lightbulb className="h-10 w-10 mx-auto mb-3 opacity-50" />
                Nicio sugestie primită încă.
              </div>
            ) : (
              <div className="space-y-3">
                {suggestions.map((s) => (
                  <div key={s.id} data-testid={`suggestion-${s.id}`} className="bg-[#141414] border border-white/10 rounded-xl p-4">
                    <div className="flex items-center justify-between mb-2">
                      <div>
                        <p className="font-semibold text-sm">{s.name}</p>
                        <p className="text-xs text-white/40">{s.email} · {new Date(s.created_at).toLocaleString("ro-RO")}</p>
                      </div>
                      <span className="px-2 py-0.5 rounded-full bg-[#22c55e]/15 text-[#22c55e] text-[10px] font-bold uppercase">{s.status}</span>
                    </div>
                    <p className="text-white/80 text-sm">{s.text}</p>
                  </div>
                ))}
              </div>
            )}
          </TabsContent>

          <TabsContent value="members">
            <AdminMembers />
          </TabsContent>

          <TabsContent value="accounts">
            <AdminPendingAccounts />
          </TabsContent>

          <TabsContent value="tickets">
            <AdminTickets />
          </TabsContent>

          <TabsContent value="chat">
            <AdminChat />
          </TabsContent>

          <TabsContent value="announcements">
            <AdminAnnouncements />
          </TabsContent>

          <TabsContent value="platform">
            <div className="max-w-xl space-y-6">
              <AdminDesktopApp />
              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><ServerCog className="h-5 w-5 text-[#ffcc00]" /> Mod mentenanță</h2>
                <p className="text-sm text-white/50 mb-5">Când e activat, întreaga platformă este blocată pentru utilizatori. Doar adminii se pot loga și naviga.</p>
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/5">
                  <div>
                    <p className="font-semibold">Platformă în mentenanță</p>
                    <p className={`text-xs ${maintenance ? "text-[#ec1c24]" : "text-[#22c55e]"}`}>{maintenance ? "ACTIVĂ - utilizatorii nu au acces" : "Inactivă - platforma funcționează normal"}</p>
                  </div>
                  <Switch data-testid="maintenance-toggle" checked={maintenance} onCheckedChange={toggleMaintenance} />
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6" data-testid="spin-page-card">
                <h2 className="font-display text-2xl mb-1">🎡 Roata norocului (/spin)</h2>
                <p className="text-sm text-white/50 mb-5">Când e dezactivată, pagina /spin afișează mesajul că nu este disponibilă momentan și nimeni nu poate roti.</p>
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/5">
                  <div>
                    <p className="font-semibold">Pagina /spin disponibilă</p>
                    <p className={`text-xs ${spinPage ? "text-[#22c55e]" : "text-[#ec1c24]"}`}>{spinPage ? "ACTIVĂ - utilizatorii pot roti" : "Indisponibilă - se afișează mesajul"}</p>
                  </div>
                  <Switch data-testid="spin-page-toggle" checked={spinPage} onCheckedChange={toggleSpinPage} />
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6" data-testid="vision-page-card">
                <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><Megaphone className="h-5 w-5 text-[#3b9cff]" /> Pagina „Viitorul Cartoonix”</h2>
                <p className="text-sm text-white/50 mb-5">Când e activată, toți vizitatorii (inclusiv Wiki) văd doar mesajul despre viitorul Cartoonix. Utilizatorii nu se pot conecta; doar adminii au acces.</p>
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/5">
                  <div>
                    <p className="font-semibold">Mesaj comunitate activ</p>
                    <p className={`text-xs ${visionPage ? "text-[#ec1c24]" : "text-[#22c55e]"}`}>{visionPage ? "ACTIVĂ - utilizatorii văd doar mesajul" : "Inactivă - platforma funcționează normal"}</p>
                  </div>
                  <Switch data-testid="vision-page-toggle" checked={visionPage} onCheckedChange={toggleVisionPage} />
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><Ban className="h-5 w-5 text-[#ec1c24]" /> Dezactivează playerele</h2>
                <p className="text-sm text-white/50 mb-5">Când e activat, playerul video este dezactivat pentru TOATE episoadele din platformă. În locul lui apare caseta „Momentan indisponibil”. Nu afectează Cinema sau Live TV.</p>
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/5">
                  <div>
                    <p className="font-semibold">Playere episoade dezactivate</p>
                    <p className={`text-xs ${playersDisabled ? "text-[#ec1c24]" : "text-[#22c55e]"}`}>{playersDisabled ? "DEZACTIVATE - episoadele nu pot fi vizionate" : "Active - episoadele pot fi vizionate normal"}</p>
                  </div>
                  <Switch data-testid="players-disabled-toggle" checked={playersDisabled} onCheckedChange={togglePlayers} />
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><ImageOff className="h-5 w-5 text-[#ffcc00]" /> Rame avatar</h2>
                <p className="text-sm text-white/50 mb-5">Controlează afișarea ramelor decorative de pe avatare (inelul auriu PLUS pe profil, etc.). Dezactivează dacă nu vrei să apară nicăieri în platformă.</p>
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/5">
                  <div>
                    <p className="font-semibold">Rame avatar active</p>
                    <p className={`text-xs ${avatarFrames ? "text-[#22c55e]" : "text-white/50"}`}>{avatarFrames ? "Vizibile - ramele decorative apar pe toată platforma" : "Ascunse - avatarele apar fără rame decorative"}</p>
                  </div>
                  <Switch data-testid="avatar-frames-toggle" checked={avatarFrames} onCheckedChange={toggleAvatarFrames} />
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><Heart className="h-5 w-5 text-[#ec1c24]" /> Donații</h2>
                <p className="text-sm text-white/50 mb-5">Activează/dezactivează pagina și butonul „Donează”. Când e dezactivat, dispare din bară pentru utilizatori și rămâne vizibil doar pentru admini.</p>
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/5">
                  <div>
                    <p className="font-semibold">Donații active</p>
                    <p className={`text-xs ${donateEnabled ? "text-[#22c55e]" : "text-[#ec1c24]"}`}>{donateEnabled ? "Vizibile - toți utilizatorii văd butonul „Donează”" : "Dezactivate - vizibile doar pentru admini"}</p>
                  </div>
                  <Switch data-testid="donate-toggle" checked={donateEnabled} onCheckedChange={toggleDonate} />
                </div>
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/5 mt-3">
                  <div className="flex-1 pr-4">
                    <p className="font-semibold">Bonus NIX la donații</p>
                    <p className="text-xs text-white/50">Procent extra de NIX acordat la fiecare donație. Ex: 50% → la 10 RON se primesc 15 NIX în loc de 10.</p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <input
                      data-testid="donation-bonus-input"
                      type="number"
                      min={0}
                      max={1000}
                      step={1}
                      value={donationBonus}
                      onChange={(e) => setDonationBonus(e.target.value)}
                      className="w-20 bg-black/40 border border-white/10 rounded-lg px-3 py-2 text-right font-bold focus:outline-none focus:border-[#ffcc00]"
                    />
                    <span className="text-white/50 font-bold">%</span>
                    <button
                      data-testid="donation-bonus-save"
                      onClick={saveDonationBonus}
                      disabled={savingDonationBonus}
                      className="px-4 py-2 rounded-lg bg-[#ec1c24] text-white text-sm font-bold hover:bg-[#ff2d36] transition-colors duration-200 disabled:opacity-60"
                    >
                      {savingDonationBonus ? "..." : "Salvează"}
                    </button>
                  </div>
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><span className="text-2xl leading-none">🎃</span> Mod Halloween</h2>
                <p className="text-sm text-white/50 mb-5">Activează tema de Halloween pe pagina Cartoonix Land (`/land`). La activare se folosește harta de Halloween cu efect de glow în centru. La dezactivare revine harta normală.</p>
                <div className="flex items-center justify-between p-4 rounded-xl bg-white/5">
                  <div>
                    <p className="font-semibold">Mod Halloween</p>
                    <p className={`text-xs ${halloween ? "text-[#ff7a18]" : "text-white/50"}`}>{halloween ? "ACTIV - Cartoonix Land afișează tema de Halloween" : "Inactiv - Cartoonix Land afișează harta normală"}</p>
                  </div>
                  <Switch data-testid="halloween-toggle" checked={halloween} onCheckedChange={toggleHalloween} />
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <div className="flex items-center justify-between mb-1">
                  <h2 className="font-display text-2xl flex items-center gap-2"><Tv className="h-5 w-5 text-[#ec1c24]" /> Durate reale Live TV</h2>
                </div>
                <p className="text-sm text-white/50 mb-5">Recalculează durata reală (ffprobe) a tuturor episoadelor și o salvează în <code className="text-white/70">live_durations</code>, ca programul Live TV să nu mai sară/repete. Rulează în fundal, ușor (nu încetinește redarea). Necesită <b>ffprobe/ffmpeg instalat pe VPS</b>.</p>
                <div className="p-4 rounded-xl bg-white/5 space-y-3">
                  {precalc?.running ? (
                    <div data-testid="precalc-progress">
                      <div className="flex items-center justify-between text-sm mb-1">
                        <span className="text-white/70">Se calculează... {precalc.done}/{precalc.total}</span>
                        <span className="text-[#ffcc00] font-semibold">{precalc.updated} salvate</span>
                      </div>
                      <div className="h-2 rounded-full bg-white/10 overflow-hidden">
                        <div className="h-full bg-[#ec1c24] transition-all duration-500" style={{ width: `${precalc.total ? Math.round((precalc.done / precalc.total) * 100) : 0}%` }} />
                      </div>
                    </div>
                  ) : (
                    <div className="text-xs text-white/50">
                      {precalc?.finished_at ? (
                        <span data-testid="precalc-done">Ultima recalculare: {precalc.updated} durate salvate · {precalc.failed} eșuate · {precalc.skipped_short} prea scurte{precalc.error ? ` · eroare: ${precalc.error}` : ""}</span>
                      ) : (
                        <span>Nu a fost rulată încă în această sesiune.</span>
                      )}
                    </div>
                  )}
                  <button
                    data-testid="precalc-start-btn"
                    onClick={startPrecalc}
                    disabled={startingPrecalc || precalc?.running}
                    className="w-full py-2.5 rounded-lg bg-[#ec1c24] text-white font-bold hover:bg-[#ff2d36] transition-colors duration-200 disabled:opacity-60 flex items-center justify-center gap-2"
                  >
                    <Tv className="h-4 w-4" /> {precalc?.running ? "Se recalculează..." : "Recalculează durate Live TV"}
                  </button>
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <div className="flex items-center justify-between mb-1">
                  <h2 className="font-display text-2xl flex items-center gap-2"><RotateCcw className="h-5 w-5 text-[#ffcc00]" /> Resetare avatare</h2>
                </div>
                <p className="text-sm text-white/50 mb-5">Resetează avatarul <b>tuturor</b> utilizatorilor la imaginea default (silueta generică). Fiecare utilizator își poate schimba apoi avatarul din nou din profil.</p>
                <div className="flex items-center gap-4 p-4 rounded-xl bg-white/5">
                  <img src="/avatars/default-user.jpg" alt="avatar default" className="h-12 w-12 rounded-full object-cover bg-white/10 shrink-0" />
                  <div className="flex-1 min-w-0">
                    <p className="font-semibold">Avatar global (default)</p>
                    <p className="text-xs text-white/50">Se aplică la toți utilizatorii deodată.</p>
                  </div>
                  <button
                    data-testid="reset-avatars-btn"
                    onClick={resetAvatars}
                    disabled={resettingAvatars}
                    className="shrink-0 px-5 py-2.5 rounded-lg bg-[#ec1c24] text-white font-bold hover:bg-[#ff2d36] transition-colors duration-200 disabled:opacity-60 flex items-center gap-2"
                  >
                    <RotateCcw className="h-4 w-4" /> {resettingAvatars ? "Se resetează..." : "Resetează global"}
                  </button>
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <div className="flex items-center justify-between mb-1">
                  <h2 className="font-display text-2xl flex items-center gap-2"><ServerCog className="h-5 w-5 text-[#ffcc00]" /> Popup promoțional</h2>
                  <Switch data-testid="promo-toggle" checked={!!promo.enabled} onCheckedChange={(v) => savePromo({ enabled: v })} />
                </div>
                <p className="text-sm text-white/50 mb-5">Apare pe pagina principală doar utilizatorilor care NU sunt PLUS. Comută switch-ul pentru a-l activa/dezactiva (dezactivat = șters de pe site).</p>
                <div className="space-y-3">
                  <input data-testid="promo-title" value={promo.title || ""} onChange={(e) => setP("title", e.target.value)} placeholder="Titlu" className={input} />
                  <textarea value={promo.message || ""} onChange={(e) => setP("message", e.target.value)} placeholder="Mesaj (ex: abonează-te acum și primești badge-ul auriu...)" rows={3} className={`${input} resize-none`} />
                  <div className="grid grid-cols-2 gap-3">
                    <input data-testid="promo-price-old" value={promo.price_old || ""} onChange={(e) => setP("price_old", e.target.value)} placeholder="Preț vechi (ex: 80 RON)" className={input} />
                    <input data-testid="promo-price-new" value={promo.price_new || ""} onChange={(e) => setP("price_new", e.target.value)} placeholder="Preț nou (ex: 50 RON)" className={input} />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <input value={promo.cta_label || ""} onChange={(e) => setP("cta_label", e.target.value)} placeholder="Text buton (ex: Vreau PLUS)" className={input} />
                    <input value={promo.cta_link || ""} onChange={(e) => setP("cta_link", e.target.value)} placeholder="Link buton (ex: /plus)" className={input} />
                  </div>
                  <button data-testid="promo-save" onClick={() => savePromo()} disabled={savingPromo} className="w-full py-2.5 rounded-lg bg-[#ffcc00] text-black font-bold hover:brightness-110 disabled:opacity-60">
                    {savingPromo ? "Se salvează..." : "Salvează popup"}
                  </button>
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <div className="flex items-center justify-between mb-1">
                  <h2 className="font-display text-2xl flex items-center gap-2"><MessagesSquare className="h-5 w-5 text-[#ffcc00]" /> Caseta chat (colț dreapta-jos)</h2>
                  <Switch data-testid="widget-toggle" checked={!!chatWidget.enabled} onCheckedChange={(v) => saveWidget({ enabled: v })} />
                </div>
                <p className="text-sm text-white/50 mb-5">O casetă mică flotantă în colțul din dreapta-jos care duce la chat. Comută switch-ul pentru a o activa/dezactiva pe tot site-ul.</p>
                <div className="space-y-3">
                  <input data-testid="widget-text" value={chatWidget.text || ""} onChange={(e) => setW("text", e.target.value)} placeholder="Text (ex: Hai la discuție, hai pe chat!)" className={input} />
                  <input data-testid="widget-image" value={chatWidget.image_url || ""} onChange={(e) => setW("image_url", e.target.value)} placeholder="URL imagine fundal (ex: /chat-widget-bg.webp)" className={input} />
                  <input data-testid="widget-link" value={chatWidget.link || ""} onChange={(e) => setW("link", e.target.value)} placeholder="Link la click (ex: /lobby/chat)" className={input} />
                  {chatWidget.image_url && (
                    <div className="rounded-xl overflow-hidden border border-white/10 h-24 w-64 relative" style={{ backgroundImage: `url(${chatWidget.image_url})`, backgroundSize: "cover", backgroundPosition: "center" }}>
                      <div className="absolute inset-0 bg-gradient-to-r from-black/80 via-black/40 to-transparent" />
                      <div className="relative h-full flex items-center px-4">
                        <p className="text-white font-display text-lg leading-tight drop-shadow">{chatWidget.text || "Hai pe chat!"}</p>
                      </div>
                    </div>
                  )}
                  <button data-testid="widget-save" onClick={() => saveWidget()} disabled={savingWidget} className="w-full py-2.5 rounded-lg bg-[#ffcc00] text-black font-bold hover:brightness-110 disabled:opacity-60">
                    {savingWidget ? "Se salvează..." : "Salvează caseta"}
                  </button>
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <div className="flex items-center justify-between mb-1">
                  <h2 className="font-display text-2xl flex items-center gap-2"><Crown className="h-5 w-5 text-[#ffcc00]" /> Caseta PLUS (colț dreapta-jos)</h2>
                  <Switch data-testid="pluswidget-toggle" checked={!!plusWidget.enabled} onCheckedChange={(v) => savePlusWidget({ enabled: v })} />
                </div>
                <p className="text-sm text-white/50 mb-5">A doua casetă flotantă, în spatele celei de chat. Cele două se rotesc automat între ele; când închizi una, apare cealaltă.</p>
                <div className="space-y-3">
                  <input data-testid="pluswidget-text" value={plusWidget.text || ""} onChange={(e) => setPW("text", e.target.value)} placeholder="Text (ex: Abonează-te la Cartoonix PLUS!)" className={input} />
                  <input data-testid="pluswidget-image" value={plusWidget.image_url || ""} onChange={(e) => setPW("image_url", e.target.value)} placeholder="URL imagine fundal (ex: /plus-widget-bg.webp)" className={input} />
                  <input data-testid="pluswidget-link" value={plusWidget.link || ""} onChange={(e) => setPW("link", e.target.value)} placeholder="Link la click (ex: /plus)" className={input} />
                  {plusWidget.image_url && (
                    <div className="rounded-xl overflow-hidden border border-white/10 h-24 w-64 relative" style={{ backgroundImage: `url(${plusWidget.image_url})`, backgroundSize: "cover", backgroundPosition: "center" }}>
                      <div className="absolute inset-0 bg-gradient-to-r from-black/80 via-black/40 to-transparent" />
                      <div className="relative h-full flex items-center px-4">
                        <p className="text-white font-display text-lg leading-tight drop-shadow">{plusWidget.text || "Abonează-te la PLUS!"}</p>
                      </div>
                    </div>
                  )}
                  <button data-testid="pluswidget-save" onClick={() => savePlusWidget()} disabled={savingPlusWidget} className="w-full py-2.5 rounded-lg bg-[#ffcc00] text-black font-bold hover:brightness-110 disabled:opacity-60">
                    {savingPlusWidget ? "Se salvează..." : "Salvează caseta PLUS"}
                  </button>
                </div>
              </div>

              <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
                <div className="flex items-center justify-between mb-1">
                  <h2 className="font-display text-2xl flex items-center gap-2"><Heart className="h-5 w-5 text-[#22c55e]" /> Caseta Donează (colț dreapta-jos)</h2>
                  <Switch data-testid="donatewidget-toggle" checked={!!donateWidget.enabled} onCheckedChange={(v) => saveDonateWidget({ enabled: v })} />
                </div>
                <p className="text-sm text-white/50 mb-5">Casetă flotantă care încurajează donațiile. Se rotește împreună cu celelalte casete; la click duce la linkul setat (implicit pagina de donații).</p>
                <div className="space-y-3">
                  <input data-testid="donatewidget-text" value={donateWidget.text || ""} onChange={(e) => setDW("text", e.target.value)} placeholder="Text (ex: Susține proiectul Cartoonix)" className={input} />
                  <input data-testid="donatewidget-image" value={donateWidget.image_url || ""} onChange={(e) => setDW("image_url", e.target.value)} placeholder="URL imagine fundal (ex: /donate-widget-bg.png)" className={input} />
                  <input data-testid="donatewidget-link" value={donateWidget.link || ""} onChange={(e) => setDW("link", e.target.value)} placeholder="Link la click (ex: https://cartoonix.ro/doneaza)" className={input} />
                  {donateWidget.image_url && (
                    <div className="rounded-xl overflow-hidden border border-white/10 h-24 w-64 relative" style={{ backgroundImage: `url(${donateWidget.image_url})`, backgroundSize: "cover", backgroundPosition: "center" }}>
                      <div className="absolute inset-0 bg-gradient-to-r from-black/80 via-black/40 to-transparent" />
                      <div className="relative h-full flex items-center px-4">
                        <p className="text-white font-display text-lg leading-tight drop-shadow">{donateWidget.text || "Susține proiectul Cartoonix"}</p>
                      </div>
                    </div>
                  )}
                  <button data-testid="donatewidget-save" onClick={() => saveDonateWidget()} disabled={savingDonateWidget} className="w-full py-2.5 rounded-lg bg-[#22c55e] text-black font-bold hover:brightness-110 disabled:opacity-60">
                    {savingDonateWidget ? "Se salvează..." : "Salvează caseta Donează"}
                  </button>
                </div>
              </div>
            </div>
          </TabsContent>

          <TabsContent value="rewards">
            <AdminRewards />
          </TabsContent>

          <TabsContent value="donations">
            <AdminDonations />
          </TabsContent>

          <TabsContent value="xmas">
            <AdminXmas />
          </TabsContent>

          <TabsContent value="spin">
            <AdminSpin />
          </TabsContent>

          <TabsContent value="cinema">
            <CinemaAdmin />
          </TabsContent>

          <TabsContent value="feedback">
            <AdminFeedback />
          </TabsContent>

          <TabsContent value="stats">
            <AdminStats />
          </TabsContent>
        </Tabs>
      </div>

      <AdminShowEditor
        show={editingShow}
        open={!!editingShow}
        onOpenChange={(o) => !o && setEditingShow(null)}
        onSaved={load}
      />
    </div>
  );
};

export default Admin;
