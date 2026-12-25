import { Link } from 'react-router-dom'
import { Mark } from '../components/Mark.jsx'
import { useTitle } from '../useTitle.js'

export function About() {
  useTitle('How it works')
  return (
    <div className="page prose">
      <h1>The internet is a group chat, and everyone talks at once.</h1>
      <p className="lead">About 88,000 networks tell each other which addresses they can reach. The protocol is BGP. There is no central map, only the conversation.</p>
      <p>When a network drops out of that conversation, its addresses stop existing for everyone else. In October 2021 Facebook did it to itself, and was gone for about six hours.</p>
      <p>The RIPE NCC listens from routers around the world and publishes everything it hears. That is a wonderful thing to give away, and far too much to read. So this site reads it, and writes down the parts that matter.</p>

      <h2>What counts as something happening</h2>
      <h3><Mark kind="visibility_loss" severity="medium" /> Lost visibility</h3>
      <p>RIPE publishes how many vantage points normally carry each route. When at least 60% of them withdraw it, and it stays that way for two minutes, we call it lost. Routes one network loses together become one event, and it closes when they are back. If a broader route still covers the addresses, we say so, because most traffic will still get through.</p>
      <h3><Mark kind="origin_change" severity="medium" /> New origin</h3>
      <p>A route announced by a network that doesn't normally announce it, or a piece of somebody else's block, seen by at least 10 vantage points in 5 networks and 3 collectors. It closes when they stop seeing it. We check it against RPKI, the public record of who may announce what. We never call it a hijack, because the route alone can't tell you that.</p>
      <h3><Mark kind="flapping" severity="medium" /> Flapping</h3>
      <p>A route withdrawn at least four times in ten minutes as seen by at least a quarter of the vantage points that carry it. Often a failing link or a misbehaving router.</p>

      <h2>Where it is blind</h2>
      <ul>
        <li>We see routes, not traffic. A network can be reachable with a broken route, and broken with perfect ones.</li>
        <li>What's normal comes from a RIPE snapshot that is up to eight hours old.</li>
        <li>After a restart the detector listens for 15 minutes before it says anything. What is still broken then, it reports. Events that were open are marked as lost track of.</li>
        <li>The country is where the network is registered, which isn't always where it is.</li>
        <li>A quiet page means nothing crossed these thresholds. It doesn't mean the internet is fine.</li>
      </ul>

      <h2>What it keeps about you</h2>
      <p>No cookies, no analytics, no accounts. Your address is held in memory for a short while to count requests, and to guess which network you're on. It isn't written down. A pinned network stays in your browser.</p>

      <h2>Thanks</h2>
      <p>
        To the <a href="https://www.ripe.net/analyse/internet-measurements/routing-information-service-ris/">RIPE NCC's Routing Information Service</a> for the feed, the snapshots and the names, and to <a href="https://console.rpki-client.org/">rpki-client</a> for the RPKI data. Neither has anything to do with this site. And to Cloudflare, whose write-ups are why this exists.
      </p>
      <p><a href="https://github.com/Ausnguy/Interdomain">The code is open</a>, and <Link to="/feed">so is the feed</Link>.</p>
    </div>
  )
}
