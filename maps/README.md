# Cartes hors ligne

- `tiles/` : tuiles téléchargées par `python3 scripts/fetch_tiles.py` (non commitées). Le dashboard les utilise en priorité, sans internet.
- Plan du bâtiment : déposez une image ici (ex. `plan.png`) puis renseignez `plan` dans `config/site.json` :

```json
"plan": { "image": "/maps/plan.png", "bounds": [[36.80645, 10.18145], [36.80690, 10.18215]], "opacity": 0.75 }
```

`bounds` = coins sud-ouest et nord-est du plan en GPS (calculés depuis le point d'ancrage et les dimensions du bâtiment).
