import { useState } from "react";
import MapZap from "./Widgets/MapZap/MapZap";
import CheerChomp from "./Widgets/CheerChomp/CheerChomp";
import StepsAnimated from "./Components/StepsAnimated/StepsAnimated";
import BurjBlast from "./Widgets/BurjBlast/BurjBlast";
import "./App.css";

function App() {
  const [count, setCount] = useState(0);

  return (
    <div className=" ">
      <BurjBlast />
    </div>
  );
}

export default App;
