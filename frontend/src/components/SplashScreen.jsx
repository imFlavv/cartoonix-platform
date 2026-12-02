import { motion } from "framer-motion";
import { LOGO_CHRISTMAS, SPLASH_BG_CHRISTMAS } from "@/data/constants";

export const SplashScreen = () => {
  return (
    <div
      data-testid="splash-screen"
      className="fixed inset-0 z-[100] flex flex-col items-center justify-center bg-[#0a0a0a] overflow-hidden"
      style={{
        backgroundImage: `url("${SPLASH_BG_CHRISTMAS}")`,
        backgroundSize: "cover",
        backgroundPosition: "center",
        backgroundRepeat: "no-repeat",
      }}
    >
      {/* dark overlay for readability */}
      <div className="absolute inset-0 bg-black/60" />
      {/* radial glow */}
      <div className="absolute inset-0 opacity-40" style={{
        background:
          "radial-gradient(circle at 50% 45%, rgba(236,28,36,0.25), transparent 60%)",
      }} />
      {/* falling snowflakes */}
      {[...Array(40)].map((_, i) => {
        const size = 10 + (i % 4) * 5;
        const duration = 6 + (i % 5) * 1.5;
        const drift = (i % 2 ? 1 : -1) * (20 + (i % 3) * 15);
        return (
          <motion.span
            key={i}
            data-testid="splash-snowflake"
            className="absolute pointer-events-none select-none text-white"
            style={{
              fontSize: size,
              left: `${(i * 37) % 100}%`,
              top: `${-10 + ((i * 53) % 90)}%`,
              textShadow: "0 0 6px rgba(255,255,255,0.8)",
            }}
            initial={{ y: 0, x: 0, opacity: 0, rotate: 0 }}
            animate={{ y: "110vh", x: [0, drift, 0], opacity: [0, 0.9, 0.9, 0], rotate: 360 }}
            transition={{ duration, repeat: Infinity, ease: "linear", delay: (i % 8) * 0.15 }}
          >
            ❄
          </motion.span>
        );
      })}

      <motion.img
        src={LOGO_CHRISTMAS}
        alt="Cartoonix"
        className="cx-pop relative w-60 md:w-80 object-contain drop-shadow-[0_10px_40px_rgba(236,28,36,0.5)]"
        data-testid="splash-logo"
      />

      <div className="relative mt-12 ml-5 md:ml-7 w-56 md:w-72 h-1.5 rounded-full bg-white/10 overflow-hidden">
        <div className="cx-loadbar h-full rounded-full" style={{ background: "linear-gradient(90deg,#ec1c24,#ffcc00)" }} />
      </div>
      <motion.p
        className="relative mt-5 ml-5 md:ml-7 text-sm tracking-[0.3em] text-white/50 uppercase"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ delay: 0.6 }}
      >
        Se încarcă nostalgia...
      </motion.p>
    </div>
  );
};
