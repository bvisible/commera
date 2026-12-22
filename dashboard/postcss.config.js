import tailwindcss from 'tailwindcss'
import autoprefixer from 'autoprefixer'
import pageWidthQueries from './pageWidthQueries.js'
// //// Neoffice — Karla's spacing and weight, not Inter's (neoType.js)
import neoType from './neoType.js'

export default {
  plugins: [tailwindcss(), autoprefixer(), pageWidthQueries(), neoType()], // //// Neoffice
}
