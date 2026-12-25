import { Link } from 'react-router-dom'
import { KindLine } from '../components/RouteLine.jsx'
import { useTitle } from '../useTitle.js'

export function About() {
  useTitle('How it works')
  return (
    <div className="page prose">
      <div className="band"><h1>How it works</h1></div>
      <p>Networks use BGP to tell each other which IP addresses they can reach. If a network's routes are withdrawn, the rest of the internet can't find it. That is what happened to Facebook for about six hours in October 2021.</p>
      <p>RIPE NCC runs route collectors around the world. Routers at other networks peer with them and send every update they get, and RIPE publishes the result as <a href="https://ris-live.ripe.net/">RIS Live</a>. It comes to roughly 10,000 route changes a second. Interdomain reads that stream and looks for three kinds of event. In all of them, a "peer" is one of the routers feeding a collector.</p>

      <h2>Visibility loss</h2>
      <figure className="example"><KindLine kind="visibility_loss" width={360} height={28} /><figcaption>The route is there, disappears, then comes back.</figcaption></figure>
      <p>At least 60% of the peers that normally carry a prefix have withdrawn it for two minutes. Prefixes that one network loses together are grouped into one event, which closes when they return. If a less specific route still covers the addresses, the event says so and is rated low, since most traffic will probably still get through.</p>

      <h2>Origin change</h2>
      <figure className="example"><KindLine kind="origin_change" width={360} height={28} /><figcaption>Another network announces the route, then it goes back.</figcaption></figure>
      <p>A prefix, or part of one, is announced by a network that doesn't normally announce it, and at least 10 peers in 5 networks on 3 collectors see it. The event closes when they stop seeing it. Each one is checked against RPKI, where address owners publish which networks may announce their space. An origin change can be a hijack, but it's often a planned move, so the site doesn't label any of them as hijacks.</p>

      <h2>Flapping</h2>
      <figure className="example"><KindLine kind="flapping" width={360} height={28} /><figcaption>The route keeps dropping and returning.</figcaption></figure>
      <p>A quarter of the peers that carry a prefix each see it withdrawn at least four times in ten minutes. The usual causes are a bad link or a misbehaving router.</p>

      <h2>Limitations</h2>
      <ul>
        <li>It only sees routes. A network can have working routes and still be down, or lose a route without anyone noticing.</li>
        <li>"Normal" comes from a RIPE snapshot that can be up to eight hours old.</li>
        <li>After a restart, nothing is reported for 15 minutes. Events that were open before the restart are closed with "end not recorded".</li>
        <li>Countries are where a network is registered, which may differ from where it operates.</li>
      </ul>

      <h2>Privacy</h2>
      <p>There are no cookies, analytics or accounts. Your IP address is kept in memory for a short time for rate limiting and to look up which network you're on. It isn't logged. A pinned network is saved in your browser only.</p>

      <h2>Data sources</h2>
      <p>
        Routing data, baselines and network names come from the <a href="https://www.ripe.net/analyse/internet-measurements/routing-information-service-ris/">RIPE NCC Routing Information Service</a>. RPKI data comes from <a href="https://console.rpki-client.org/">rpki-client</a>. Neither is affiliated with this site.
      </p>
      <p>The idea came from reading Cloudflare's posts about BGP outages. The code is <a href="https://github.com/Ausnguy/Interdomain">on GitHub</a>, and the events are also available as a <Link to="/feed">feed</Link>.</p>
    </div>
  )
}
