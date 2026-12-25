import '@fontsource-variable/commissioner/wght.css'
import '@fontsource-variable/martian-mono/wdth.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import { Shell } from './components/Shell.jsx'
import { About } from './pages/About.jsx'
import { Crash, NotFound } from './pages/Crash.jsx'
import { EventPage } from './pages/EventPage.jsx'
import { Feed } from './pages/Feed.jsx'
import { Home } from './pages/Home.jsx'
import { NetworkPage } from './pages/NetworkPage.jsx'
import { PrefixPage } from './pages/PrefixPage.jsx'
import './styles.css'

const router = createBrowserRouter([
  {
    element: <Shell />,
    errorElement: <Crash />,
    children: [
      { path: '/', element: <Home /> },
      { path: '/event/:id', element: <EventPage /> },
      { path: '/as/:asn', element: <NetworkPage /> },
      { path: '/prefix/*', element: <PrefixPage /> },
      { path: '/feed', element: <Feed /> },
      { path: '/about', element: <About /> },
      { path: '*', element: <NotFound /> },
    ],
  },
])

createRoot(document.getElementById('root')).render(<StrictMode><RouterProvider router={router} /></StrictMode>)
