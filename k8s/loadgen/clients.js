// Clients simulés de la boutique : le « bruit de fond » normal, jour et nuit.
// Sans clients, une panne ne se voit pas : pas de requêtes, donc ni erreurs ni latence.
import http from 'k6/http';
import { check } from 'k6';

const BOUTIQUE = __ENV.SHOP_URL || 'http://frontend.shop.svc:8000';

export const options = {
  scenarios: {
    clients: {
      // Un rythme fixe de visites, que la boutique soit rapide ou lente
      // (un client réel n'attend pas que le précédent ait fini)
      executor: 'constant-arrival-rate',
      rate: 2, // 2 visites par seconde
      timeUnit: '1s',
      duration: '24h', // puis le conteneur redémarre et recommence
      preAllocatedVUs: 5,
      maxVUs: 50, // plafond si la boutique ralentit (panne de latence)
    },
  },
};

const params = (nom) => ({
  headers: { 'Content-Type': 'application/json' },
  tags: { name: nom },
  timeout: '10s',
});

function commander(produit, quantite, attendus, nom) {
  const r = http.post(`${BOUTIQUE}/api/orders`, JSON.stringify({ product_id: produit, qty: quantite }), params(nom));
  check(r, { [`${nom} : code attendu`]: (x) => attendus.includes(x.status) });
}

export default function () {
  // Chaque visite commence par le catalogue
  const r = http.get(`${BOUTIQUE}/api/products`, params('catalogue'));
  check(r, { 'catalogue : 200': (x) => x.status === 200 });

  const tirage = Math.random();
  if (tirage < 0.15) {
    // 15 % des visites : une commande normale (environ 0,3 par seconde)
    // 409 possible si un produit est en rupture, en attendant le réassort
    commander(1 + Math.floor(Math.random() * 6), 1, [201, 409], 'commande');
  } else if (tirage < 0.17) {
    // 2 % : 5 écrans à 219 € = 1095 €, au-delà du plafond de paiement (1000 €) : refus 402
    commander(3, 5, [402, 409], 'commande_refusee');
  } else if (tirage < 0.22) {
    // 5 % : consultation des dernières commandes
    http.get(`${BOUTIQUE}/api/orders`, params('historique'));
  }
}
