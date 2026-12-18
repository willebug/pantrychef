const fs = require('fs');
const path = require('path');

const rawRecipes = require('./recipes_raw.json');

// Per-serving default quantities & units + approximate nutrition per base unit
// Nutrition: [kcal, protein_g, carbs_g, fat_g, fiber_g] per 1 unit
const INGREDIENT_DB = {
  'scallops':        { perSrv: 4,    unit: 'pcs',    nut: [30, 5.5, 1.0, 0.3, 0] },
  'cauliflower':     { perSrv: 0.25, unit: 'head',   nut: [36, 2.8, 7.2, 0.4, 2.9] },
  'butter':          { perSrv: 1,    unit: 'tbsp',   nut: [102, 0.1, 0, 11.5, 0] },
  'milk':            { perSrv: 0.25, unit: 'cup',    nut: [149, 7.7, 11.7, 7.9, 0] },
  'garlic':          { perSrv: 1.5,  unit: 'cloves', nut: [4, 0.2, 1.0, 0, 0.1] },
  'lemon':           { perSrv: 0.25, unit: 'whole',  nut: [17, 0.6, 5.4, 0.2, 1.6] },
  'olive oil':       { perSrv: 0.75, unit: 'tbsp',   nut: [119, 0, 0, 13.5, 0] },
  'shrimp':          { perSrv: 0.35, unit: 'lb',     nut: [450, 95, 1, 5, 0] },
  'okra':            { perSrv: 0.5,  unit: 'cup',    nut: [33, 1.9, 7.5, 0.2, 3.2] },
  'tomatoes':        { perSrv: 1,    unit: 'whole',  nut: [22, 1.1, 4.8, 0.2, 1.5] },
  'onion':           { perSrv: 0.25, unit: 'whole',  nut: [44, 1.2, 10.3, 0.1, 1.9] },
  'bell pepper':     { perSrv: 0.5,  unit: 'whole',  nut: [30, 1.0, 7.0, 0.3, 2.5] },
  'rice':            { perSrv: 0.5,  unit: 'cup',    nut: [338, 6.6, 74, 0.6, 1.2] },
  'pasta':           { perSrv: 3,    unit: 'oz',     nut: [105, 3.6, 21, 0.5, 1.1] },
  'basil':           { perSrv: 0.25, unit: 'cup',    nut: [6, 0.8, 0.7, 0.2, 0.4] },
  'parmesan cheese': { perSrv: 2,    unit: 'tbsp',   nut: [43, 3.8, 0.4, 2.9, 0] },
  'chicken breast':  { perSrv: 0.4,  unit: 'lb',     nut: [500, 94, 0, 11, 0] },
  'mushrooms':       { perSrv: 0.5,  unit: 'cup',    nut: [15, 2.2, 2.3, 0.2, 0.7] },
  'potatoes':        { perSrv: 0.5,  unit: 'lb',     nut: [350, 9, 79, 0.4, 9] },
  'beef':            { perSrv: 0.4,  unit: 'lb',     nut: [680, 78, 0, 39, 0] },
  'bread':           { perSrv: 2,    unit: 'slices', nut: [80, 3.0, 15, 1.0, 1.0] },
  'cheese':          { perSrv: 1.5,  unit: 'oz',     nut: [113, 7.0, 0.9, 9.3, 0] },
  'walnuts':         { perSrv: 2,    unit: 'tbsp',   nut: [98, 2.3, 2.1, 9.8, 1.0] },
  'honey':           { perSrv: 1,    unit: 'tbsp',   nut: [64, 0.1, 17.3, 0, 0] },
  'salmon':          { perSrv: 0.35, unit: 'lb',     nut: [645, 76, 0, 36, 0] },
  'mustard':         { perSrv: 1,    unit: 'tbsp',   nut: [10, 0.6, 0.9, 0.5, 0.5] },
  'spinach':         { perSrv: 1,    unit: 'cup',    nut: [7, 0.9, 1.1, 0.1, 0.7] },
  'duck':            { perSrv: 0.5,  unit: 'lb',     nut: [765, 54, 0, 60, 0] },
  'ham':             { perSrv: 0.35, unit: 'lb',     nut: [520, 68, 4, 24, 0] },
  'cranberries':     { perSrv: 0.25, unit: 'cup',    nut: [46, 0.4, 12.2, 0.1, 3.6] },
  'oats':            { perSrv: 0.5,  unit: 'cup',    nut: [154, 5.3, 27.4, 2.6, 4.1] },
  'eggs':            { perSrv: 2,    unit: 'whole',  nut: [72, 6.3, 0.4, 4.8, 0] },
  'berries':         { perSrv: 0.5,  unit: 'cup',    nut: [42, 0.6, 10.5, 0.2, 1.8] },
  'turkey':          { perSrv: 0.4,  unit: 'lb',     nut: [520, 88, 0, 16, 0] },
  'butternut squash':{ perSrv: 0.5,  unit: 'cup',    nut: [63, 1.4, 16.4, 0.1, 2.8] },
  'feta cheese':     { perSrv: 1,    unit: 'oz',     nut: [75, 4.0, 1.2, 6.0, 0] },
  'pumpkin':         { perSrv: 0.5,  unit: 'cup',    nut: [42, 1.3, 9.9, 0.3, 3.6] },
  'yogurt':          { perSrv: 0.5,  unit: 'cup',    nut: [130, 18, 8, 1.5, 0] },
  'asparagus':       { perSrv: 4,    unit: 'spears', nut: [4, 0.4, 0.8, 0, 0.4] },
  'peas':            { perSrv: 0.33, unit: 'cup',    nut: [117, 7.9, 21, 0.6, 7.4] },
  'green onion':     { perSrv: 1,    unit: 'stalk',  nut: [5, 0.3, 1.1, 0, 0.4] },
  'corn':            { perSrv: 0.5,  unit: 'cup',    nut: [132, 4.2, 29, 1.8, 3.6] },
  'beans':           { perSrv: 0.5,  unit: 'cup',    nut: [227, 15.2, 40.8, 0.9, 15.0] },
  'avocado':         { perSrv: 0.5,  unit: 'whole',  nut: [240, 3.0, 12.8, 22, 10] },
  'lime':            { perSrv: 0.5,  unit: 'whole',  nut: [20, 0.5, 7.0, 0.1, 1.9] },
  'banana':          { perSrv: 0.5,  unit: 'whole',  nut: [105, 1.3, 27, 0.4, 3.1] },
  'zucchini':        { perSrv: 0.5,  unit: 'whole',  nut: [33, 2.4, 6.1, 0.6, 2.0] },
  'tortillas':       { perSrv: 2,    unit: 'pcs',    nut: [90, 2.5, 15, 2.0, 1.5] },
  'soy sauce':       { perSrv: 1,    unit: 'tbsp',   nut: [9, 1.3, 0.8, 0.1, 0.1] },
  'broccoli':        { perSrv: 0.75, unit: 'cup',    nut: [31, 2.6, 6.0, 0.3, 2.4] },
  'cucumber':        { perSrv: 0.5,  unit: 'whole',  nut: [24, 1.0, 5.5, 0.2, 1.0] },
  'chickpeas':       { perSrv: 0.5,  unit: 'cup',    nut: [269, 14.5, 45, 4.2, 12.5] },
  'peanut butter':   { perSrv: 2,    unit: 'tbsp',   nut: [94, 4.0, 3.1, 8.0, 0.9] }
};

function roundFriendly(val) {
  if (val >= 10) return Math.round(val);
  // Round to nearest 0.25 or 0.33
  const quarters = Math.round(val * 4) / 4;
  return quarters > 0 ? quarters : 0.25;
}

const enriched = rawRecipes.map(recipe => {
  const srv = recipe.servings || 2;
  let totalKcal = 0, totalP = 0, totalC = 0, totalF = 0, totalFib = 0;

  const structuredIngredients = recipe.ingredients.map(ingName => {
    const key = ingName.toLowerCase().trim();
    const info = INGREDIENT_DB[key] || { perSrv: 1, unit: 'portion', nut: [50, 2, 6, 2, 1] };
    const qty = roundFriendly(info.perSrv * srv);
    totalKcal += info.nut[0] * qty;
    totalP += info.nut[1] * qty;
    totalC += info.nut[2] * qty;
    totalF += info.nut[3] * qty;
    totalFib += info.nut[4] * qty;
    return {
      name: ingName,
      qty,
      unit: info.unit
    };
  });

  return {
    ...recipe,
    ingredients: structuredIngredients,
    nutrition: {
      kcal: Math.round(totalKcal / srv),
      protein: Math.round(totalP / srv),
      carbs: Math.round(totalC / srv),
      fat: Math.round(totalF / srv),
      fiber: Math.round(totalFib / srv)
    }
  };
});

fs.writeFileSync(
  path.join(__dirname, 'recipes_enriched.json'),
  JSON.stringify(enriched, null, 2)
);

console.log('Enriched', enriched.length, 'recipes.');
console.log('Sample 1:', enriched[0].title, '| srv:', enriched[0].servings, '| nutrition:', enriched[0].nutrition);
console.log('Ingredients:', enriched[0].ingredients);
