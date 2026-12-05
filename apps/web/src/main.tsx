import React from 'react';
import ReactDOM from 'react-dom/client';
import {ConfigProvider} from 'antd';
import zhCN from 'antd/locale/zh_CN';
import {QueryClient,QueryClientProvider} from '@tanstack/react-query';
import App from './App';
import './styles.css';
const client=new QueryClient({defaultOptions:{queries:{retry:false,refetchOnWindowFocus:false}}});
ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><ConfigProvider locale={zhCN} theme={{token:{colorPrimary:'#3b625c',borderRadius:10,fontFamily:'-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif'}}}><QueryClientProvider client={client}><App/></QueryClientProvider></ConfigProvider></React.StrictMode>);
