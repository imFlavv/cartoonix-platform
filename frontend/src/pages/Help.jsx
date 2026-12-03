import { NavBar } from "@/components/NavBar";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";
import { FACEBOOK_URL } from "@/data/constants";
import { Facebook, MessageCircle, Palette, Heart, Search, Users, Smile, Ticket, Trophy, UserCog, ListPlus, Download } from "lucide-react";

const FAQ = [
  { q: "Ce este Cartoonix?", a: "Cartoonix este platforma ta de streaming cu desenele copilăriei de pe Cartoon Network, Jetix, Minimax și Boomerang." },
  { q: "Ce include Cartoonix PLUS?", a: "PLUS îți deblochează streaming fără reclame, descărcări offline, avatare exclusive, efecte și fonturi în chat, cameră de chat PLUS și playlisturi nelimitate — la o singură plată, pe viață." },
  {
    q: "Cum schimb fontul din chat?",
    icon: Palette,
    a: "Fonturile și stilul mesajelor din chat sunt o funcție PLUS. Intră în Setări (meniul din dreapta sus → Settings), mergi la secțiunea „Stil chat”, alege fontul dorit (de ex. serif, mono, cursive, handwritten) și apasă Salvează. Mesajele tale din chat vor apărea imediat cu noul font.",
  },
  {
    q: "Cum adaug un episod la favorite?",
    icon: Heart,
    a: "Deschide pagina unui desen animat și apasă iconița inimă ❤️ din dreptul episodului dorit. Inima devine roșie când episodul e la favorite. Îl poți elimina apăsând din nou pe inimă. Găsești toate favoritele tale în bibliotecă.",
  },
  {
    q: "Cum caut un desen animat?",
    icon: Search,
    a: "Folosește bara de căutare din meniul de sus (iconița lupă). Scrie numele desenului și rezultatele apar instant pe măsură ce tastezi — apasă pe cel dorit pentru a-l deschide.",
  },
  {
    q: "Cum creez o vizionare în grup (Watch Party)?",
    icon: Users,
    a: "Intră în secțiunea Watch Party din Lobby și creează o cameră. Ca proprietar, controlezi redarea (play/pauză) pentru toți participanții și poți invita prieteni după numele lor. Membrii FREE pot invita 1 prieten, iar cei PLUS până la 5.",
  },
  {
    q: "Cum folosesc emoji în chat?",
    icon: Smile,
    a: "În chat, apasă butonul cu fața zâmbitoare 🙂 de lângă câmpul de scris și alege emoji-ul dorit — se va insera automat în mesaj.",
  },
  {
    q: "Cum îmi schimb numele afișat?",
    icon: UserCog,
    a: "Mergi în Setări → „Nume afișat”, scrie noul nume și salvează. Atenție: numele poate fi schimbat o singură dată la 30 de zile.",
  },
  {
    q: "Cum folosesc un cod de reducere la PLUS?",
    icon: Ticket,
    a: "Pe pagina de plată (Cartoonix PLUS), apasă „Add promotion code” / „Adaugă cod promoțional”, introdu codul și aplică-l. Prețul se actualizează automat înainte de finalizarea plății.",
  },
  {
    q: "Cum funcționează clasamentul (Leaderboard)?",
    icon: Trophy,
    a: "Clasamentul din Lobby afișează cei mai activi membri pe baza timpului petrecut pe platformă. Cu cât urmărești mai mult conținut, cu atât urci în clasament.",
  },
  {
    q: "Cum îmi creez un playlist?",
    icon: ListPlus,
    a: "Pe pagina unui desen, apasă butonul + din dreptul unui episod și alege un playlist existent sau creează unul nou. Membrii PLUS au playlisturi nelimitate.",
  },
  {
    q: "Cum descarc un episod?",
    icon: Download,
    a: "Membrii PLUS pot descărca orice episod apăsând pe iconița de descărcare din dreptul fiecărui episod, pentru vizionare offline.",
  },
  { q: "Pot anula abonamentul oricând?", a: "Cartoonix PLUS este o plată unică, pe viață — nu există o reînnoire lunară de anulat. Odată activat, accesul rămâne pe contul tău." },
];

const Help = () => (
  <div className="min-h-screen bg-[#0a0a0a] text-white">
    <NavBar />
    <div className="pt-24 px-4 md:px-12 pb-16 max-w-3xl mx-auto">
      <h1 className="font-display text-4xl md:text-5xl mb-2">Help Center</h1>
      <p className="text-white/50 mb-8">Întrebări frecvente și suport</p>

      <Accordion type="single" collapsible className="space-y-3">
        {FAQ.map((f, i) => {
          const Icon = f.icon;
          return (
            <AccordionItem key={i} value={`item-${i}`} className="bg-[#0f0f0f] border border-white/10 rounded-xl px-4">
              <AccordionTrigger data-testid={`faq-trigger-${i}`} className="text-left font-semibold hover:no-underline">
                <span className="flex items-center gap-2">
                  {Icon && <Icon className="h-4 w-4 text-[#ffcc00]" />} {f.q}
                </span>
              </AccordionTrigger>
              <AccordionContent className="text-white/70">
                {f.content ? f.content : f.a}
              </AccordionContent>
            </AccordionItem>
          );
        })}
      </Accordion>

      <div className="mt-10 p-6 bg-[#0f0f0f] border border-white/10 rounded-2xl">
        <h2 className="font-display text-2xl mb-3">Ai nevoie de ajutor?</h2>
        <div className="flex flex-wrap gap-3">
          <a href={FACEBOOK_URL} target="_blank" rel="noreferrer" className="flex items-center gap-2 px-5 py-2.5 rounded-full bg-white/10 hover:bg-white/20 font-semibold transition-colors duration-200">
            <Facebook className="h-4 w-4" /> Facebook
          </a>
          <a href="https://discord.gg" target="_blank" rel="noreferrer" className="flex items-center gap-2 px-5 py-2.5 rounded-full bg-white/10 hover:bg-white/20 font-semibold transition-colors duration-200">
            <MessageCircle className="h-4 w-4" /> Discord
          </a>
        </div>
      </div>
    </div>
  </div>
);

export default Help;
