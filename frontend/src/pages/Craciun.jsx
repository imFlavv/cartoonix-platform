import { Link } from "react-router-dom";
import { NavBar } from "@/components/NavBar";
import { CHAT_BG_CHRISTMAS, XMAS_GIF } from "@/data/constants";

const Craciun = () => (
  <div className="min-h-screen relative text-white overflow-hidden bg-[#0a0a0a]">
    <div className="absolute inset-0 bg-cover bg-center" style={{ backgroundImage: `url("${CHAT_BG_CHRISTMAS}")` }} />
    <div className="absolute inset-0 bg-gradient-to-b from-black/40 via-black/55 to-black/80" />
    <NavBar />
    <div className="relative z-10 min-h-screen flex flex-col items-center justify-center px-4 pt-20 text-center" data-testid="craciun-coming-soon">
      <img src={XMAS_GIF} alt="Crăciun Fericit" className="w-40 md:w-52 drop-shadow-[0_10px_30px_rgba(0,0,0,0.6)]" />
      <h1 className="font-display text-6xl md:text-8xl mt-4 tracking-wide text-white drop-shadow-[0_4px_24px_rgba(236,28,36,0.7)]">
        În Curând!
      </h1>
      <p className="mt-4 max-w-lg text-white/80 text-lg">
        Pregătim ceva magic pentru sărbători. Evenimentul de Crăciun Cartoonix vine foarte curând! 🎄
      </p>
      <Link to="/home" data-testid="craciun-back" className="mt-8 px-6 py-3 rounded-full bg-[#ec1c24] hover:bg-[#d01017] font-semibold transition-colors">
        Înapoi acasă
      </Link>
    </div>
  </div>
);

export default Craciun;
